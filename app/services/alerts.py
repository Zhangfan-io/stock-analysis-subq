# -*- coding: utf-8 -*-
"""确定性持仓提醒（第一版三条，全部本地可算、无 AI、无外部事件抓取）：

1. rebalance   季度再平衡日 → 动作清单（股/债目标、单票上限、每只买卖金额/股数）；
2. weight_cap  单票权重超限（> max(单票上限, 上限倍数×目标权重)）→ 到下一个再平衡日修剪，不临时操作；
3. ex_dividend 除权除息日临近（本地 dividend_events.csv）→ 派现/送转 + 红利税提示。

规则引擎是纯函数 ``evaluate_alerts``；``AlertService`` 只负责读写 SQLite（政策、逻辑档案、提醒事件）。
提醒事件以 ``dedupe_key`` 唯一约束防重复（同一季度/同一除权日只生成一条），状态 unread → read → acked。
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AlertEvent, Holding, PortfolioAccount, PortfolioPolicy, StrategyRevision, Thesis
from app.services import dividends as div_mod
from app.services.codes import hk_board_lot, normalize_holding_code
from app.services.valuation import ValuationService
from app.utils import calendar_today, utcnow

DEFAULT_CALENDAR_PATH = Path(__file__).resolve().parents[2] / "data" / "trade_calendar.csv"
SEVERITY_ORDER = {"P0": 0, "P1": 1, "P2": 2}
RULE_LABELS = {"rebalance": "季度再平衡日", "weight_cap": "单票权重超限", "ex_dividend": "除权除息"}
ACK_ACTIONS = ("sold", "hold", "ignored")


# ── 交易日历 / 再平衡日（纯函数） ──────────────────────────────────────────────

def quarter_index(d: date) -> tuple[int, int]:
    return d.year, (d.month - 1) // 3 + 1


def quarter_label(d: date) -> str:
    y, q = quarter_index(d)
    return f"{y}Q{q}"


def quarter_last_trading_day(d: date, calendar: list[date] | None) -> date:
    """d 所在季度的最后一个交易日（calendar 缺失该季度时退回最后一个工作日）。"""
    y, q = quarter_index(d)
    start = date(y, (q - 1) * 3 + 1, 1)
    em = q * 3
    end = date(y, em, monthrange(y, em)[1])
    if calendar:
        in_q = [x for x in calendar if start <= x <= end]
        if in_q:
            return max(in_q)
    while end.weekday() >= 5:
        end -= timedelta(days=1)
    return end


def next_rebalance_date(today: date, calendar: list[date] | None) -> date:
    """今天（含）之后最近的季度最后交易日；若本季度的已过则取下一季度。"""
    end = quarter_last_trading_day(today, calendar)
    if end >= today:
        return end
    y, q = quarter_index(today)
    probe = date(y + 1, 1, 1) if q == 4 else date(y, q * 3 + 1, 1)
    return quarter_last_trading_day(probe, calendar)


def load_trade_calendar(path: str | Path | None = None) -> list[date]:
    """读本地交易日历 CSV（scripts/fetch_calendar.py 生成；只读文件，运行时绝不联网）。"""
    p = Path(path) if path else DEFAULT_CALENDAR_PATH
    if not p.exists():
        return []
    try:
        df = pd.read_csv(p)
        col = df.columns[0]
        dates = pd.to_datetime(df[col], errors="coerce").dropna()
        return sorted({ts.date() for ts in dates})
    except Exception:
        return []


def load_dividend_events_map() -> dict[str, list[dict]]:
    """本地分红事件表 → {code: [{ex_date: date, cash_per_share, bonus_per_share}]}。"""
    df = div_mod.load_events(required=False)
    out: dict[str, list[dict]] = {}
    for row in df.itertuples(index=False):
        out.setdefault(str(row.code), []).append(
            {"ex_date": pd.Timestamp(row.ex_date).date(), "cash_per_share": float(row.cash_per_share),
             "bonus_per_share": float(row.bonus_per_share)}
        )
    return out


# ── 目标权重 / 再平衡清单（纯函数） ─────────────────────────────────────────────

def _stocks(items: list[dict]) -> list[dict]:
    return [it for it in items if (it.get("asset_class") or "stock") == "stock" and it.get("market_value_cny") is not None]


def effective_stock_cap(raw_weight: float, policy: dict) -> float:
    """单票有效上限：max(single_stock_cap, single_stock_cap_multiple × 原始目标权重)。

    与政策原文"单票上限 10%（或 目标权重×2.0，取高者）"一致；再平衡目标与超限提醒**共用**本函数。
    - multiple=2.0：raw=17.5% → 上限 35%，目标=min(17.5%,35%)=17.5%（4 只可凑满 70% 股票目标）→ 语义为"容忍带"。
    - multiple=0.0：上限=10% 硬上限，目标=min(17.5%,10%)=10%（4 只合计 40%）→ 语义为"硬上限"。
    """
    cap = float(policy.get("single_stock_cap", 0.10))
    mult = float(policy.get("single_stock_cap_multiple", 2.0))
    return max(cap, mult * max(0.0, float(raw_weight)))


def target_weights(stock_items: list[dict], policy: dict, theses_by_code: dict[str, dict]) -> dict[str, dict]:
    """每只股票的目标权重（占总资产）：逻辑档案里填了 target_weight 用它，其余均分剩余股票仓位；再按有效单票上限封顶。"""
    n = len(stock_items)
    if n == 0:
        return {}
    stock_target = float(policy.get("stock_target", 0.70))
    explicit: dict[str, float] = {}
    for it in stock_items:
        th = theses_by_code.get(it["code"]) or {}
        tw = th.get("target_weight")
        if tw is not None:
            explicit[it["code"]] = max(0.0, float(tw))
    remaining = max(stock_target - sum(explicit.values()), 0.0)
    rest = [it["code"] for it in stock_items if it["code"] not in explicit]
    equal_w = (remaining / len(rest)) if rest else 0.0
    out: dict[str, dict] = {}
    for it in stock_items:
        c = it["code"]
        raw = explicit[c] if c in explicit else equal_w
        out[c] = {"raw": raw, "target": min(raw, effective_stock_cap(raw, policy))}
    return out


def build_rebalance_plan(snapshot: dict, policy: dict, theses_by_code: dict[str, dict]) -> dict:
    """按投资政策算出的再平衡动作清单（人民币口径；A 股股数按 100 股向下取整，港股给估算股数）。"""
    items = snapshot.get("items") or []
    summary = snapshot.get("summary") or {}
    total = float(summary.get("total_assets") or 0.0)
    fx_hkd = float(((snapshot.get("fx") or {}).get("HKDCNY")) or 1.0)
    cash = float((snapshot.get("account") or {}).get("cash") or 0.0)
    stocks = _stocks(items)
    bonds = [it for it in items if (it.get("asset_class") or "stock") == "bond" and it.get("market_value_cny") is not None]
    weights = target_weights(stocks, policy, theses_by_code)

    rows: list[dict] = []
    for it in stocks:
        c = it["code"]
        mv = float(it.get("market_value_cny") or 0.0)
        price = it.get("price")
        w = weights[c]
        target_value = total * w["target"]
        delta = target_value - mv
        row = {
            "code": c, "name": it.get("name") or c, "currency": it.get("currency") or "CNY",
            "price": price, "shares": it.get("shares"), "asset_class": "stock",
            "current_value_cny": round(mv, 2),
            "current_weight_pct": round(mv / total * 100.0, 2) if total > 0 else None,
            "raw_target_weight_pct": round(w["raw"] * 100.0, 2),
            "target_weight_pct": round(w["target"] * 100.0, 2),
            "target_value_cny": round(target_value, 2),
            "delta_cny": round(delta, 2),
            "action": "买入" if delta > 1e-6 else ("卖出" if delta < -1e-6 else "不变"),
            "order_shares": None, "order_note": None,
        }
        if abs(delta) > 1e-6 and price and float(price) > 0:
            if row["currency"] == "CNY":
                row["order_shares"] = int(abs(delta) // (float(price) * 100.0)) * 100
                row["order_note"] = "100 股整数倍"
                if row["order_shares"] == 0:
                    row["action"] = "不足一手"
                    row["order_note"] = "不足 100 股（1 手），不操作"
            else:
                lot = hk_board_lot(c)
                price_cny = float(price) * fx_hkd
                if lot:
                    row["order_shares"] = int(abs(delta) // (price_cny * lot)) * lot
                    row["order_note"] = f"按每手 {lot} 股取整（1 手≈¥{price_cny * lot:,.0f}）"
                    if row["order_shares"] == 0:
                        row["action"] = "不足一手"
                        row["order_note"] = f"不足一手（每手 {lot} 股≈¥{price_cny * lot:,.0f}），不操作"
                else:
                    row["order_shares"] = int(abs(delta) / price_cny)
                    row["order_note"] = "未配置每手股数：仅估算股数，需人工核对每手"
        rows.append(row)

    stock_value = sum(float(it.get("market_value_cny") or 0.0) for it in stocks)
    bond_value = sum(float(it.get("market_value_cny") or 0.0) for it in bonds)
    capped_stock_target = sum(weights[it["code"]]["target"] for it in stocks)
    nonstock_target = total * (1.0 - capped_stock_target)
    nonstock_current = total - stock_value
    non_delta = nonstock_target - nonstock_current
    non_stock = {
        "target_value_cny": round(nonstock_target, 2),
        "current_value_cny": round(nonstock_current, 2),
        "delta_cny": round(non_delta, 2),
        "action": "买入" if non_delta > 1e-6 else ("卖出" if non_delta < -1e-6 else "不变"),
        "bond_holdings_value_cny": round(bond_value, 2),
        "cash": round(cash, 2),
    }

    notes: list[str] = []
    bond_target = float(policy.get("bond_target", 0.30))
    if not bonds and cash <= 0:
        notes.append(f"尚未录入债券/现金（政策目标 {bond_target * 100:.0f}%）：当前按已录入的股票计算，债券/现金只给目标金额。")
    if stocks and capped_stock_target < float(policy.get("stock_target", 0.70)) - 1e-9:
        notes.append(
            f"受单票上限 {float(policy['single_stock_cap']) * 100:.1f}% 约束，{len(stocks)} 只股票目标合计 "
            f"{capped_stock_target * 100:.1f}%（政策股票目标 {float(policy['stock_target']) * 100:.0f}%），"
            f"其余 {100 - capped_stock_target * 100:.1f}% 归债券/现金。"
        )
    if not stocks:
        notes.append("没有可估值的股票持仓，无法生成再平衡清单。")

    return {
        "total_assets_cny": round(total, 2),
        "stock_target_pct": round(float(policy.get("stock_target", 0.70)) * 100.0, 2),
        "bond_target_pct": round(bond_target * 100.0, 2),
        "single_stock_cap_pct": round(float(policy.get("single_stock_cap", 0.10)) * 100.0, 2),
        "capped_stock_target_pct": round(capped_stock_target * 100.0, 2),
        "rows": rows,
        "non_stock": non_stock,
        "notes": notes,
    }


# ── 提醒评估（纯函数） ─────────────────────────────────────────────────────────

def evaluate_alerts(snapshot: dict, policy: dict, theses_by_code: dict[str, dict],
                    calendar: list[date] | None, dividend_events: dict[str, list[dict]] | None,
                    today: date) -> list[dict]:
    """输入当前快照 + 政策 + 逻辑档案 + 日历 + 分红事件 + 今天 → 候选提醒（未落库；dedupe_key 保证幂等）。"""
    out: list[dict] = []
    items = snapshot.get("items") or []
    total = float((snapshot.get("summary") or {}).get("total_assets") or 0.0)
    stocks = _stocks(items)
    weights = target_weights(stocks, policy, theses_by_code)
    qlabel = quarter_label(today)

    # 1) 季度再平衡日（本季度最后一个交易日当天及之后，每季度一条）
    qend = quarter_last_trading_day(today, calendar)
    if today >= qend and stocks:
        plan = build_rebalance_plan(snapshot, policy, theses_by_code)
        n_buy = sum(1 for r in plan["rows"] if r["action"] == "买入")
        n_sell = sum(1 for r in plan["rows"] if r["action"] == "卖出")
        message = (
            f"今天（{today.isoformat()}）是 {qlabel} 最后一个交易日。按 股 {plan['stock_target_pct']:.0f}% / 债 "
            f"{plan['bond_target_pct']:.0f}% 目标、单票上限 {plan['single_stock_cap_pct']:.0f}%：{n_sell} 只减、{n_buy} 只加；"
            f"债券/现金目标 {plan['non_stock']['target_value_cny']:,.0f} 元（当前 {plan['non_stock']['current_value_cny']:,.0f} 元）。"
        )
        out.append({
            "dedupe_key": f"rebalance:{qlabel}", "severity": "P0", "rule_type": "rebalance", "code": None,
            "period_key": qlabel, "title": f"{qlabel} 季度再平衡日：动作清单", "message": message, "facts": plan,
        })

    # 2) 单票权重超限（每季度每只一条；上限 = max(单票上限, 上限倍数 × 目标权重)，与 target_weights 共用 effective_stock_cap）
    cap = float(policy.get("single_stock_cap", 0.10))
    mult = float(policy.get("single_stock_cap_multiple", 2.0))
    for it in stocks:
        mv = float(it.get("market_value_cny") or 0.0)
        if total <= 0:
            continue
        w = mv / total
        info = weights[it["code"]]
        limit = effective_stock_cap(info["raw"], policy)
        if w > limit + 1e-9:
            facts = {
                "weight_pct": round(w * 100.0, 2), "limit_pct": round(limit * 100.0, 2),
                "target_weight_pct": round(info["raw"] * 100.0, 2), "cap_pct": round(cap * 100.0, 2),
                "cap_multiple": mult, "market_value_cny": round(mv, 2), "total_assets_cny": round(total, 2),
                "target_value_cny": round(total * info["raw"], 2),
                "excess_over_target_cny": round(mv - total * info["raw"], 2),
                "price": it.get("price"), "currency": it.get("currency") or "CNY",
            }
            out.append({
                "dedupe_key": f"weight_cap:{it['code']}:{qlabel}", "severity": "P0", "rule_type": "weight_cap",
                "code": it["code"], "period_key": qlabel,
                "title": f"{it.get('name') or it['code']} 单票权重超限：{w * 100:.1f}% > {limit * 100:.1f}%",
                "message": (
                    f"占总资产 {w * 100:.2f}%，超过上限 {limit * 100:.1f}%（单票上限 {cap * 100:.0f}% 与目标权重 "
                    f"{info['raw'] * 100:.2f}%×{mult:g} 取高者；目标权重 {info['raw'] * 100:.2f}%）。"
                    "按规则到下一个再平衡日修剪超出部分，不临时操作。"
                ),
                "facts": facts,
            })

    # 3) 除权除息日临近（本地分红事件表；每只每个除权日一条）
    look = int(policy.get("ex_dividend_lookahead_days") or 0)
    if look > 0 and dividend_events:
        for it in items:
            code = it.get("code") or ""
            for ev in dividend_events.get(code) or []:
                ex = ev.get("ex_date")
                if not isinstance(ex, date) or not (today <= ex <= today + timedelta(days=look)):
                    continue
                cash_ps = float(ev.get("cash_per_share") or 0.0)
                bonus = float(ev.get("bonus_per_share") or 0.0)
                parts = []
                if cash_ps > 0:
                    parts.append(f"每股派现 {cash_ps:.4g} 元（税前）")
                if bonus > 0:
                    parts.append(f"每股送转 {bonus:.4g} 股")
                what = "、".join(parts) or "除权除息"
                out.append({
                    "dedupe_key": f"ex_dividend:{code}:{ex.isoformat()}", "severity": "P1", "rule_type": "ex_dividend",
                    "code": code, "period_key": ex.isoformat(),
                    "title": f"{it.get('name') or code} 将于 {ex.isoformat()} 除权除息",
                    "message": (
                        f"{what}（股权登记日/除权日以公司公告为准）。红利税按持股期在卖出时补扣：≤1 个月 20%、"
                        "1 个月~1 年 10%、超过 1 年 0%。"
                    ),
                    "facts": {"ex_date": ex.isoformat(), "days_until": (ex - today).days,
                              "cash_per_share": cash_ps, "bonus_per_share": bonus},
                })
    return out


# ── 序列化 ─────────────────────────────────────────────────────────────────────

POLICY_CHANGE_KEYS = ("stock_target", "single_stock_cap", "single_stock_cap_multiple", "ex_dividend_lookahead_days")


def validate_policy_changes(changes: dict) -> dict:
    """校验并归一化政策修改（只取已知字段，None 忽略）；不合法抛 ValueError（供 update_policy 与提案校验共用）。"""
    out: dict = {}
    if "stock_target" in changes and changes["stock_target"] is not None:
        v = float(changes["stock_target"])
        if not (0.0 < v < 1.0):
            raise ValueError("股票目标比例须在 (0, 1) 之间（如 0.7 = 70%）")
        out["stock_target"] = round(v, 6)
    if "single_stock_cap" in changes and changes["single_stock_cap"] is not None:
        v = float(changes["single_stock_cap"])
        if not (0.0 < v <= 1.0):
            raise ValueError("单票上限须在 (0, 1] 之间（如 0.1 = 占总资产 10%）")
        out["single_stock_cap"] = round(v, 6)
    if "single_stock_cap_multiple" in changes and changes["single_stock_cap_multiple"] is not None:
        v = float(changes["single_stock_cap_multiple"])
        if not (1.0 <= v <= 10.0):
            raise ValueError("单票上限倍数须在 [1, 10] 之间（如 2 = 目标权重的 2 倍）")
        out["single_stock_cap_multiple"] = v
    if "ex_dividend_lookahead_days" in changes and changes["ex_dividend_lookahead_days"] is not None:
        v = int(changes["ex_dividend_lookahead_days"])
        if not (1 <= v <= 60):
            raise ValueError("除权除息提醒提前天数须在 1~60 之间")
        out["ex_dividend_lookahead_days"] = v
    return out


def policy_to_dict(p: PortfolioPolicy) -> dict:
    return {
        "stock_target": p.stock_target, "bond_target": p.bond_target,
        "stock_target_pct": round(p.stock_target * 100.0, 2), "bond_target_pct": round(p.bond_target * 100.0, 2),
        "single_stock_cap": p.single_stock_cap, "single_stock_cap_pct": round(p.single_stock_cap * 100.0, 2),
        "single_stock_cap_multiple": p.single_stock_cap_multiple,
        "rebalance_rule": p.rebalance_rule,
        "ex_dividend_lookahead_days": p.ex_dividend_lookahead_days,
    }


def thesis_to_dict(t: Thesis) -> dict:
    return {
        "code": t.code, "buy_reason": t.buy_reason, "sell_conditions": t.sell_conditions,
        "target_price": t.target_price, "valuation_range": t.valuation_range,
        "target_weight": t.target_weight,
        "target_weight_pct": round(t.target_weight * 100.0, 2) if t.target_weight is not None else None,
        "updated_at": t.updated_at.isoformat(sep=" ") if t.updated_at else None,
    }


def event_to_dict(e: AlertEvent) -> dict:
    return {
        "id": e.id, "dedupe_key": e.dedupe_key, "severity": e.severity, "rule_type": e.rule_type,
        "rule_label": RULE_LABELS.get(e.rule_type, e.rule_type), "code": e.code, "period_key": e.period_key,
        "title": e.title, "message": e.message, "facts": e.facts, "status": e.status,
        "ack_action": e.ack_action, "ack_note": e.ack_note,
        "created_at": e.created_at.isoformat(sep=" ") if e.created_at else None,
        "acked_at": e.acked_at.isoformat(sep=" ") if e.acked_at else None,
    }


# ── 服务：政策 / 逻辑档案 / 提醒 ───────────────────────────────────────────────

class AlertService:
    """政策、逻辑档案、提醒事件的读写；评估调用 ValuationService.snapshot（唯一估值出口）。"""

    def __init__(self, valuation_service: ValuationService, *, calendar: list[date] | None = None,
                 dividend_events: dict[str, list[dict]] | None = None, today_fn=calendar_today):
        self.valuation = valuation_service
        self.calendar = sorted(calendar) if calendar else []
        self._dividend_events = dividend_events
        self._today_fn = today_fn

    # ── 政策 ────────────────────────────────────────────────────────────────
    def get_policy(self, db: Session) -> PortfolioPolicy:
        p = db.get(PortfolioPolicy, 1)
        if p is None:
            p = PortfolioPolicy(id=1, stock_target=0.70, bond_target=0.30, single_stock_cap=0.10,
                                single_stock_cap_multiple=2.0, rebalance_rule="quarterly_last_trading_day",
                                ex_dividend_lookahead_days=14)
            db.add(p)
            db.commit()
            db.refresh(p)
        return p

    def update_policy(self, db: Session, changes: dict, *, source: str = "manual",
                      report_name: str | None = None) -> PortfolioPolicy:
        p = self.get_policy(db)
        normalized = validate_policy_changes(changes)
        if normalized:
            if "stock_target" in normalized:
                p.stock_target = normalized["stock_target"]
                p.bond_target = round(1.0 - p.stock_target, 6)
            if "single_stock_cap" in normalized:
                p.single_stock_cap = normalized["single_stock_cap"]
            if "single_stock_cap_multiple" in normalized:
                p.single_stock_cap_multiple = normalized["single_stock_cap_multiple"]
            if "ex_dividend_lookahead_days" in normalized:
                p.ex_dividend_lookahead_days = normalized["ex_dividend_lookahead_days"]
            db.add(StrategyRevision(target="policy", code=None, changes=normalized, snapshot=policy_to_dict(p),
                                    source=(source or "manual"), report_name=report_name))
        db.commit()
        db.refresh(p)
        return p

    # ── 逻辑档案 ────────────────────────────────────────────────────────────
    def list_theses(self, db: Session) -> list[Thesis]:
        return list(db.scalars(select(Thesis).order_by(Thesis.code.asc())).all())

    def theses_map(self, db: Session) -> dict[str, dict]:
        return {
            t.code: {"buy_reason": t.buy_reason, "sell_conditions": t.sell_conditions, "target_price": t.target_price,
                     "valuation_range": t.valuation_range, "target_weight": t.target_weight}
            for t in self.list_theses(db)
        }

    def upsert_thesis(self, db: Session, code: str, fields: dict, *, source: str = "manual",
                      report_name: str | None = None) -> Thesis:
        code = normalize_holding_code(code)
        t = db.scalar(select(Thesis).where(Thesis.code == code))
        if t is None:
            t = Thesis(code=code)
            db.add(t)
        if "buy_reason" in fields:
            t.buy_reason = (fields["buy_reason"] or "").strip() or None
        if "sell_conditions" in fields:
            t.sell_conditions = (fields["sell_conditions"] or "").strip() or None
        if "valuation_range" in fields:
            t.valuation_range = (fields["valuation_range"] or "").strip()[:200] or None
        if "target_price" in fields:
            v = fields["target_price"]
            if v is None:
                t.target_price = None
            else:
                v = float(v)
                if v <= 0:
                    raise ValueError("目标价必须大于 0（不知道可留空）")
                t.target_price = round(v, 4)
        if "target_weight" in fields:
            v = fields["target_weight"]
            if v is None:
                t.target_weight = None
            else:
                v = float(v)
                if not (0.0 < v <= 1.0):
                    raise ValueError("目标权重须在 (0, 1] 之间（占总资产比例，如 0.15 = 15%）")
                t.target_weight = round(v, 6)
        db.flush()
        snap = thesis_to_dict(t)
        rev_changes = {k: snap.get(k) for k in fields.keys() if k in snap and k != "updated_at"}
        if rev_changes:
            db.add(StrategyRevision(target="thesis", code=code, changes=rev_changes, snapshot=snap,
                                    source=(source or "manual"), report_name=report_name))
        db.commit()
        db.refresh(t)
        return t

    def delete_thesis(self, db: Session, code: str, *, source: str = "manual", report_name: str | None = None) -> None:
        code = normalize_holding_code(code)
        t = db.scalar(select(Thesis).where(Thesis.code == code))
        if t is None:
            raise ValueError("逻辑档案不存在")
        db.add(StrategyRevision(target="thesis", code=code, changes={"deleted": True}, snapshot=None,
                                source=(source or "manual"), report_name=report_name))
        db.delete(t)
        db.commit()

    # ── 提醒 ────────────────────────────────────────────────────────────────
    def _dividends(self) -> dict[str, list[dict]]:
        if self._dividend_events is None:
            self._dividend_events = load_dividend_events_map()
        return self._dividend_events

    def evaluate(self, db: Session, today: date | None = None) -> dict:
        """评估一次（幂等，同 dedupe_key 不重复新建）；已有未处理提醒会刷新事实；条件解除的单票超限自动解除。

        - 新建：候选 dedupe_key 不存在 → 写入（created）；
        - 刷新：已有且未被用户处理（或之前自动解除）→ 事实变化时更新 title/message/facts；自动解除后再次触发 → 重新置为未读（updated）；
        - 解除：``weight_cap`` 提醒在本季度已不再满足条件且未处理 → 自动标记 acked / ack_action=resolved（resolved）；
        - 用户处理过（sold / hold / ignored）的提醒不再改动。
        """
        today = today or self._today_fn()
        snapshot = self.valuation.snapshot(db, today=today)
        policy = policy_to_dict(self.get_policy(db))
        candidates = evaluate_alerts(snapshot, policy, self.theses_map(db), self.calendar, self._dividends(), today)
        existing_list = list(db.scalars(select(AlertEvent)).all())
        by_key = {e.dedupe_key: e for e in existing_list}
        cand_keys = {c["dedupe_key"] for c in candidates}
        created = updated = resolved = 0
        for cand in candidates:
            ev = by_key.get(cand["dedupe_key"])
            if ev is None:
                db.add(AlertEvent(**cand))
                created += 1
                continue
            if ev.status == "acked" and ev.ack_action != "resolved":
                continue  # 用户已处理：不再改写
            reopen = ev.status == "acked" and ev.ack_action == "resolved"
            changed = (ev.facts != cand["facts"] or ev.message != cand["message"] or ev.title != cand["title"])
            if changed or reopen:
                ev.title = cand["title"]
                ev.message = cand["message"]
                ev.facts = cand["facts"]
                if reopen:
                    ev.status = "unread"
                    ev.ack_action = None
                    ev.ack_note = None
                    ev.acked_at = None
                updated += 1
        qlabel = quarter_label(today)
        for ev in existing_list:
            if ev.rule_type != "weight_cap" or ev.dedupe_key in cand_keys or ev.period_key != qlabel:
                continue
            if ev.status != "acked":
                ev.status = "acked"
                ev.ack_action = "resolved"
                ev.ack_note = "条件已解除（自动）"
                ev.acked_at = utcnow()
                resolved += 1
        db.commit()
        return {"created": created, "updated": updated, "resolved": resolved,
                "candidates": len(candidates), "today": today.isoformat()}

    def snapshot(self, db: Session, today: date | None = None) -> dict:
        """提醒中心用：政策 + 下次再平衡日 + 提醒列表 + 未读数 + 数据完整性提示（不联网）。"""
        today = today or self._today_fn()
        policy = self.get_policy(db)
        events = list(db.scalars(select(AlertEvent)).all())
        events.sort(key=lambda e: (SEVERITY_ORDER.get(e.severity, 9), -e.id))
        unread = sum(1 for e in events if e.status == "unread")
        acc = db.get(PortfolioAccount, 1)
        cash = float(acc.cash) if acc else 0.0
        has_bond = db.scalar(select(Holding).where(Holding.asset_class == "bond")) is not None
        warnings: list[str] = []
        if not has_bond and cash <= 0:
            warnings.append(
                f"尚未录入债券/现金（政策目标 {policy.bond_target * 100:.0f}%）：单票权重与再平衡清单仅按已录入的股票计算。"
            )
        return {
            "today": today.isoformat(),
            "policy": policy_to_dict(policy),
            "next_rebalance": next_rebalance_date(today, self.calendar).isoformat(),
            "warnings": warnings,
            "unread": unread,
            "alerts": [event_to_dict(e) for e in events],
        }

    def mark_read(self, db: Session, event_id: int) -> AlertEvent:
        e = db.get(AlertEvent, event_id)
        if e is None:
            raise ValueError("提醒不存在")
        if e.status == "unread":
            e.status = "read"
            db.commit()
            db.refresh(e)
        return e

    def ack(self, db: Session, event_id: int, action: str, note: str | None = None) -> AlertEvent:
        e = db.get(AlertEvent, event_id)
        if e is None:
            raise ValueError("提醒不存在")
        action = (action or "").strip().lower()
        if action not in ACK_ACTIONS:
            raise ValueError("处理动作只能是 sold（已卖出）/ hold（继续持有）/ ignored（忽略）")
        e.status = "acked"
        e.ack_action = action
        e.ack_note = (note or "").strip() or None
        e.acked_at = utcnow()
        db.commit()
        db.refresh(e)
        return e
