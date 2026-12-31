# -*- coding: utf-8 -*-
"""持仓分析（agent 工作流；工具内不调用任何模型 API、不存密钥、不改数据库）：

1. 导出只读上下文包 ``data/analysis/context_YYYY-MM-DD.md`` / ``.json``：
   投资政策 + 持仓估值快照 + 逻辑档案 + 未处理提醒 + 未来除权除息 + 数据完整性 + 任务与输出格式；
2. 你用自己已有的 agent（OpenCode / Codex / Claude Code…）按 ``docs/agent_playbooks/holdings_review.md``
   分析并写报告 ``data/analysis/report_*.md``（开头可用 ``---`` 包 JSON front-matter，含每只持仓的 thesis_status）；
3. 本模块只读写本地文件：列出 / 读取 / 删除报告、解析 front-matter、汇总最近复核状态；不写数据库、不生成提醒。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.models import Holding, Proposal
from app.services.alerts import AlertService, build_rebalance_plan
from app.services.report_export import _data_root
from app.services.valuation import ValuationService
from app.utils import calendar_today

THESIS_STATUSES = ("intact", "watch", "broken", "unknown")
THESIS_STATUS_LABELS = {"intact": "完好", "watch": "需观察", "broken": "逻辑破坏", "unknown": "未知"}
PLAYBOOK_REL = "docs/agent_playbooks/holdings_review.md"
REPORT_NAME_RE = re.compile(r"^[A-Za-z0-9_\-\.]+\.md$")
REPORT_MAX_BYTES = 2 * 1024 * 1024
MIN_DIVIDEND_LOOKAHEAD_DAYS = 30


def analysis_dir() -> Path:
    """落盘目录：``APP_DATA_DIR/analysis``，否则项目 ``data/analysis``。"""
    p = _data_root() / "analysis"
    p.mkdir(parents=True, exist_ok=True)
    return p


# ── 格式化小工具 ────────────────────────────────────────────────────────────────

def _n(v, digits: int = 2, signed: bool = False) -> str:
    if v is None:
        return "—"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    s = f"{abs(x):,.{digits}f}"
    sign = "-" if x < 0 else ("+" if signed and x > 0 else "")
    return f"{sign}{s}"


def _pct(v, digits: int = 2, signed: bool = False) -> str:
    s = _n(v, digits, signed)
    return "—" if s == "—" else f"{s}%"


def _cell(v) -> str:
    return str(v if v not in (None, "") else "—").replace("|", "/").replace("\n", " ")


# ── 上下文构建（纯函数） ─────────────────────────────────────────────────────────

def build_context(*, snapshot: dict, alert_snapshot: dict, theses: list[dict], dividend_events: dict[str, list[dict]],
                  today: date, generated_at: str | None = None) -> dict:
    """组装上下文 dict（可 JSON 序列化）：事实 + 任务要求。"""
    policy = alert_snapshot.get("policy") or {}
    items = snapshot.get("items") or []
    summary = snapshot.get("summary") or {}
    theses_by = {t["code"]: t for t in theses}

    holdings = []
    for it in items:
        holdings.append({
            "code": it.get("code"), "name": it.get("name"), "asset_class": it.get("asset_class") or "stock",
            "currency": it.get("currency") or "CNY", "shares": it.get("shares"),
            "cost_price": it.get("cost_price"), "buy_date": it.get("buy_date"),
            "price": it.get("price"), "prev_close": it.get("prev_close"), "change_pct": it.get("change_pct"),
            "market_value_cny": it.get("market_value_cny"), "weight_pct": it.get("weight_pct"),
            "pnl_cny": it.get("pnl_cny"), "pnl_pct": it.get("pnl_pct"),
            "peak_price": it.get("peak_price"), "peak_date": it.get("peak_date"),
            "drawdown_pct": it.get("drawdown_pct"),
            "quote_date": it.get("quote_date"), "quote_time": it.get("quote_time"),
            "realtime": it.get("realtime"), "quote_source": it.get("quote_source"),
            "quote_error": it.get("quote_error"), "note": it.get("note"),
        })

    thesis_list = []
    for it in holdings:
        t = theses_by.get(it["code"])
        thesis_list.append({
            "code": it["code"], "name": it["name"],
            "buy_reason": t.get("buy_reason") if t else None,
            "sell_conditions": t.get("sell_conditions") if t else None,
            "target_price": t.get("target_price") if t else None,
            "valuation_range": t.get("valuation_range") if t else None,
            "target_weight": t.get("target_weight") if t else None,
            "target_weight_pct": t.get("target_weight_pct") if t else None,
            "updated_at": t.get("updated_at") if t else None,
            "filled": bool(t and any(t.get(k) for k in ("buy_reason", "sell_conditions", "target_price",
                                                         "valuation_range", "target_weight"))),
        })

    open_alerts = []
    for a in alert_snapshot.get("alerts") or []:
        if a.get("status") == "acked":
            continue
        open_alerts.append({"id": a.get("id"), "severity": a.get("severity"), "rule_type": a.get("rule_type"),
                            "rule_label": a.get("rule_label"), "code": a.get("code"), "title": a.get("title"),
                            "message": a.get("message"), "status": a.get("status"), "created_at": a.get("created_at")})

    look = max(int(policy.get("ex_dividend_lookahead_days") or 14), MIN_DIVIDEND_LOOKAHEAD_DAYS)
    upcoming_divs = []
    for it in holdings:
        for ev in dividend_events.get(it["code"]) or []:
            ex = ev.get("ex_date")
            if isinstance(ex, date) and today <= ex <= today + timedelta(days=look):
                upcoming_divs.append({
                    "code": it["code"], "name": it["name"], "ex_date": ex.isoformat(),
                    "days_until": (ex - today).days, "cash_per_share": ev.get("cash_per_share"),
                    "bonus_per_share": ev.get("bonus_per_share"),
                })
    upcoming_divs.sort(key=lambda x: (x["ex_date"], x["code"]))

    rebalance_plan = build_rebalance_plan(snapshot, policy, theses_by) if holdings else None

    warnings = list(alert_snapshot.get("warnings") or [])
    missing_cost = [h["code"] for h in holdings if h["cost_price"] is None]
    missing_quote = [h["code"] for h in holdings if h["price"] is None]
    missing_thesis = [t["code"] for t in thesis_list if not t["filled"]]
    if missing_cost:
        warnings.append(f"{len(missing_cost)} 只持仓未填成本价（{', '.join(missing_cost)}）：无法算持仓盈亏/盈亏比例。")
    if missing_quote:
        warnings.append(f"{len(missing_quote)} 只持仓暂无行情（{', '.join(missing_quote)}）：现价/市值/回撤缺失。")
    if missing_thesis:
        warnings.append(f"{len(missing_thesis)} 只持仓未填逻辑档案（{', '.join(missing_thesis)}）：无法判断「逻辑是否破坏」，只能标未知。")

    date_s = today.isoformat()
    return {
        "date": date_s,
        "generated_at": generated_at or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S"),
        "playbook": PLAYBOOK_REL,
        "context_file": f"data/analysis/context_{date_s}.md",
        "suggested_report_file": f"data/analysis/report_{date_s}.md",
        "as_of": snapshot.get("as_of") or date_s,
        "fx": snapshot.get("fx") or {},
        "summary": summary,
        "policy": policy,
        "next_rebalance": alert_snapshot.get("next_rebalance"),
        "warnings": warnings,
        "holdings": holdings,
        "theses": thesis_list,
        "open_alerts": open_alerts,
        "upcoming_dividends": upcoming_divs,
        "dividend_lookahead_days": look,
        "rebalance_plan": rebalance_plan,
        "output_contract": {
            "file": f"data/analysis/report_{date_s}.md",
            "submit_command": f"python -m app.cli report submit data/analysis/report_{date_s}.md",
            "front_matter": {"date": date_s, "model": "<agent/model 名称>",
                             "task": "review",
                             "thesis_status": {h["code"]: "intact|watch|broken|unknown" for h in holdings},
                             "proposals": [],
                             "sources": [{"ref": f"data/analysis/context_{date_s}.md", "date": date_s}]},
            "proposal_example": {
                "kind": "thesis_update", "code": holdings[0]["code"] if holdings else "601318",
                "changes": {"sell_conditions": "（建议的新卖出条件）"},
                "rationale": "为什么建议这么改（必填）", "evidence": ["context_YYYY-MM-DD.md §4", "（可选）外部资料名/日期/链接"],
            },
            "thesis_status_values": {k: THESIS_STATUS_LABELS[k] for k in THESIS_STATUSES},
        },
    }


def render_context_markdown(ctx: dict) -> str:
    """上下文 dict → 给 agent 阅读的 Markdown。"""
    L: list[str] = []
    fx = ctx.get("fx") or {}
    sm = ctx.get("summary") or {}
    pol = ctx.get("policy") or {}
    L.append(f"# 持仓分析上下文 · {ctx['date']}")
    L.append("")
    L.append(f"> 生成时间 {ctx.get('generated_at')} · 行情截至 {ctx.get('as_of')} · "
             f"汇率 1 HKD = {fx.get('HKDCNY', '—')} CNY（{fx.get('source', '—')}）")
    L.append("> 本文件由工具自动生成，只记录事实与按政策算出的清单；不构成投资建议。")
    L.append("")
    L.append("## 1. 投资政策")
    L.append("")
    L.append(f"- 股票目标 {_pct(pol.get('stock_target_pct'), 1)} / 债券+现金目标 {_pct(pol.get('bond_target_pct'), 1)}")
    L.append(f"- 单票上限 {_pct(pol.get('single_stock_cap_pct'), 1)}（或 目标权重 × {_n(pol.get('single_stock_cap_multiple'), 1)}，取高者）")
    L.append(f"- 再平衡：每季度最后一个交易日（下次：{ctx.get('next_rebalance') or '—'}）")
    L.append(f"- 除权除息提醒提前 {pol.get('ex_dividend_lookahead_days', '—')} 天")
    for w in ctx.get("warnings") or []:
        L.append(f"- ⚠ {w}")
    L.append("")
    L.append("## 2. 持仓快照（人民币口径）")
    L.append("")
    if ctx.get("holdings"):
        L.append("| 代码 | 名称 | 类别 | 股数 | 现价 | 币种 | 市值(¥) | 占比% | 成本价 | 持仓盈亏(¥) | 盈亏% | 持有期最高(日期) | 自高点回撤% | 买入日 |")
        L.append("| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
        for h in ctx["holdings"]:
            peak = f"{_n(h.get('peak_price'), 3 if h.get('currency') == 'HKD' else 2)}（{h.get('peak_date') or '—'}）"
            L.append(f"| {h['code']} | {_cell(h.get('name'))} | {h.get('asset_class')} | {_n(h.get('shares'), 0)} | "
                     f"{_n(h.get('price'), 3 if h.get('currency') == 'HKD' else 2)} | {h.get('currency')} | "
                     f"{_n(h.get('market_value_cny'))} | {_n(h.get('weight_pct'))} | {_n(h.get('cost_price'), 3)} | "
                     f"{_n(h.get('pnl_cny'), 2, True)} | {_pct(h.get('pnl_pct'), 2, True)} | {peak} | "
                     f"{_pct(h.get('drawdown_pct'), 2, True)} | {h.get('buy_date') or '—'} |")
        L.append("")
        L.append(f"汇总：总资产 {_n(sm.get('total_assets'))} 元 · 持仓市值 {_n(sm.get('market_value'))} 元 · "
                 f"可用资金 {_n(sm.get('cash'))} 元 · 持仓成本 {_n(sm.get('total_cost'))} 元 · "
                 f"持仓盈亏 {_n(sm.get('total_pnl'), 2, True)} 元（{_pct(sm.get('total_pnl_pct'), 2, True)}） · "
                 f"当日盈亏 {_n(sm.get('today_pnl'), 2, True)} 元 · 仓位 {_pct(sm.get('position_pct'), 1)}")
    else:
        L.append("（暂无持仓）")
    L.append("")
    L.append("## 3. 按政策算出的再平衡清单")
    L.append("")
    plan = ctx.get("rebalance_plan")
    if plan and plan.get("rows") is not None:
        L.append(f"总资产 {_n(plan.get('total_assets_cny'))} 元 · 股票目标 {_pct(plan.get('stock_target_pct'), 1)} · "
                 f"单票上限 {_pct(plan.get('single_stock_cap_pct'), 1)} · 封顶后股票目标合计 {_pct(plan.get('capped_stock_target_pct'), 1)}")
        L.append("")
        L.append("| 代码 | 名称 | 现价 | 当前权重% | 目标权重% | 当前市值(¥) | 目标市值(¥) | 差额(¥) | 动作 | 参考股数 | 股数说明 |")
        L.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |")
        for r in plan.get("rows") or []:
            L.append(f"| {r['code']} | {_cell(r.get('name'))} | {_n(r.get('price'), 3 if r.get('currency') == 'HKD' else 2)} | "
                     f"{_n(r.get('current_weight_pct'))} | {_n(r.get('target_weight_pct'))} | {_n(r.get('current_value_cny'))} | "
                     f"{_n(r.get('target_value_cny'))} | {_n(r.get('delta_cny'), 2, True)} | {r.get('action')} | "
                     f"{_n(r.get('order_shares'), 0)} | {_cell(r.get('order_note'))} |")
        ns = plan.get("non_stock") or {}
        L.append("")
        L.append(f"债券/现金：当前 {_n(ns.get('current_value_cny'))} 元 → 目标 {_n(ns.get('target_value_cny'))} 元"
                 f"（{ns.get('action', '—')} {_n(abs(float(ns.get('delta_cny') or 0)))} 元；其中现金 {_n(ns.get('cash'))}、"
                 f"债券持仓 {_n(ns.get('bond_holdings_value_cny'))}）。")
        for n in plan.get("notes") or []:
            L.append(f"- 注：{n}")
    else:
        L.append("（暂无）")
    L.append("")
    L.append("## 4. 逻辑档案（每只持仓：为什么买 / 什么算逻辑破坏 / 目标价与目标权重）")
    L.append("")
    for t in ctx.get("theses") or []:
        L.append(f"### {t['code']} {t.get('name') or ''}".rstrip())
        L.append("")
        if not t.get("filled"):
            L.append("- （未填逻辑档案：不要猜测买入理由，逻辑状态只能标 unknown）")
        else:
            L.append(f"- 买入理由：{t.get('buy_reason') or '—'}")
            L.append(f"- 卖出条件（逻辑破坏）：{t.get('sell_conditions') or '—'}")
            L.append(f"- 目标价：{_n(t.get('target_price'))} · 估值参考区间：{t.get('valuation_range') or '—'} · "
                     f"目标权重：{_pct(t.get('target_weight_pct'), 2) if t.get('target_weight_pct') is not None else '未设（按政策等权）'}")
        L.append("")
    if not ctx.get("theses"):
        L.append("（暂无持仓）")
    L.append("## 5. 未处理提醒（P0 / P1）")
    L.append("")
    if ctx.get("open_alerts"):
        for a in ctx["open_alerts"]:
            L.append(f"- [{a.get('severity')}] {a.get('rule_label') or a.get('rule_type')}：{a.get('title')} — {a.get('message')}")
    else:
        L.append("（无）")
    L.append("")
    L.append(f"## 6. 未来 {ctx.get('dividend_lookahead_days')} 天内除权除息")
    L.append("")
    if ctx.get("upcoming_dividends"):
        L.append("| 代码 | 名称 | 除权除息日 | 距今天数 | 每股派现(税前) | 每股送转 |")
        L.append("| --- | --- | --- | ---: | ---: | ---: |")
        for d in ctx["upcoming_dividends"]:
            L.append(f"| {d['code']} | {_cell(d.get('name'))} | {d['ex_date']} | {d['days_until']} | "
                     f"{_n(d.get('cash_per_share'), 3)} | {_n(d.get('bonus_per_share'), 3)} |")
    else:
        L.append("（无）")
    L.append("")
    L.append("## 7. 任务与输出格式")
    L.append("")
    oc = ctx.get("output_contract") or {}
    L.append(f"1. 先读 skill `.claude/skills/holdings-review/SKILL.md`（手册 `{ctx.get('playbook')}` 同为参考），严格按它做持仓分析（只读真源、不改数据库、不给交易指令、不预测短期涨跌）。")
    L.append("2. 可随时用本地 CLI 补充取数（输出 JSON）：`python -m app.cli pending` / `snapshot` / `thesis [--code]` / `policy` / `alerts [--open]` / `dividends --days 30` / `kline-stats --code <code>` / `context --out`。")
    L.append(f"3. 把报告写入 `{oc.get('file')}`（覆盖旧文件即可）：")
    L.append("   - 开头用两行 `---` 包一段 JSON front-matter（`model` 填你的 agent/模型名；`thesis_status` 每只持仓一个值："
             "intact=完好 / watch=需观察 / broken=逻辑破坏 / unknown=未知/无数据；`proposals` 可选——想建议修改逻辑档案/投资政策时写上，必须带 rationale 与 evidence；`sources` 写来源）：")
    L.append("")
    L.append("   ```")
    L.append("   ---")
    L.append("   " + json.dumps(oc.get("front_matter"), ensure_ascii=False))
    L.append("   ---")
    L.append("   ```")
    L.append("   - proposal 示例（agent 不能直接改真源，只能提案；由用户在「持仓分析」页采纳/拒绝）：")
    L.append("   " + json.dumps(oc.get("proposal_example"), ensure_ascii=False))
    L.append("   - 正文依次写：一句话摘要 → 逐只持仓（逻辑状态 + 支持证据 + 反方证据 + 出处 + 置信度）→ 按政策的动作（只引用第 3 节清单里的金额/股数，不要自己另算）→ 需要你决定的事 → 数据缺口与来源 → 免责声明（仅供参考，不构成投资建议）。")
    L.append(f"4. 写完必须提交校验：`{oc.get('submit_command')}`（不通过会返回逐条错误，改完重交；通过才算完成）。")
    L.append("5. 如你的 agent 能联网/读文件查公告年报：只引用查到的原文并标日期/来源；查不到或本文件缺的数据一律写「未知」，不要编造。")
    L.append("")
    return "\n".join(L)


def build_agent_prompt(date_s: str, report_rel: str | None = None) -> str:
    """给界面「复制提示词」用的短提示（任何 agent 都能用）。"""
    context_rel = f"data/analysis/context_{date_s}.md"
    report_rel = report_rel or f"data/analysis/report_{date_s}.md"
    return (
        f"请使用 holdings-review skill（.claude/skills/holdings-review/SKILL.md；手册 {PLAYBOOK_REL} 同为参考），"
        f"阅读 {context_rel}（今日持仓上下文）。\n"
        f"按 skill 完成今天的持仓分析，把报告写入 {report_rel}（Markdown，开头用 --- 包一段 JSON front-matter，"
        f"含 date/model/thesis_status：{date_s} 每只持仓给 intact|watch|broken|unknown；"
        "如需建议修改逻辑档案/投资政策，写进 proposals，带 rationale 与 evidence）。\n"
        f"完成后执行 `python -m app.cli report submit {report_rel}` 校验并提交（不通过按错误修改后重交）。\n"
        "约束：只读真源；只引用有出处的材料；数据缺失写未知；不预测短期涨跌；不用技术指标；不给交易指令；"
        "不修改任何数据库、持仓、提醒；金额/股数只引用上下文里的再平衡清单。"
    )


# ── 报告文件读写（只读/落盘） ────────────────────────────────────────────────────

def parse_report(text: str) -> tuple[dict, str]:
    """拆报告：可选 JSON front-matter（两行 ``---`` 之间的一段 JSON）+ 正文。解析失败按无 front-matter 处理。"""
    s = text.lstrip("\ufeff")
    lines = s.splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                raw = "\n".join(lines[1:i]).strip()
                try:
                    meta = json.loads(raw) if raw else {}
                except Exception:
                    return {}, s
                if isinstance(meta, dict):
                    body = "\n".join(lines[i + 1:]).lstrip("\n")
                    return meta, body
                return {}, s
    return {}, s


def _report_title(body: str, name: str) -> str:
    for line in body.splitlines():
        t = line.strip()
        if t.startswith("#"):
            return t.lstrip("#").strip() or name
    return name


def _clean_statuses(meta: dict) -> dict[str, str]:
    raw = meta.get("thesis_status") if isinstance(meta, dict) else None
    out: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            val = str(v or "").strip().lower()
            out[str(k)] = val if val in THESIS_STATUSES else "unknown"
    return out


def _report_date(meta: dict, path: Path) -> str:
    d = str((meta or {}).get("date") or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", d):
        return d
    m = re.search(r"(\d{4}-\d{2}-\d{2})", path.name)
    if m:
        return m.group(1)
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")


def list_reports() -> list[dict]:
    """列出 data/analysis/report_*.md（不含 context_*.md），按文件修改时间倒序。"""
    d = analysis_dir()
    out: list[dict] = []
    for p in sorted(d.glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.name.startswith("context_") or p.name == "README.md":
            continue
        if not REPORT_NAME_RE.match(p.name):
            continue
        try:
            if p.stat().st_size > REPORT_MAX_BYTES:
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        meta, body = parse_report(text)
        out.append({
            "name": p.name, "date": _report_date(meta, p), "title": _report_title(body, p.name),
            "meta": meta, "thesis_status": _clean_statuses(meta),
            "model": meta.get("model") if isinstance(meta.get("model"), str) else None,
            "size_kb": round(p.stat().st_size / 1024.0, 1),
            "updated_at": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return out


def latest_thesis_statuses(reports: list[dict] | None = None) -> dict[str, dict]:
    """取最新一份带 thesis_status 的报告，汇总每只持仓的最近复核状态。"""
    reports = reports if reports is not None else list_reports()
    for r in reports:  # 已按时间倒序
        st = r.get("thesis_status") or {}
        if st:
            return {code: {"status": status, "label": THESIS_STATUS_LABELS.get(status, status),
                           "date": r.get("date"), "report": r.get("name")} for code, status in st.items()}
    return {}


def _check_report_name(name: str) -> str:
    if not REPORT_NAME_RE.match(name or "") or name.startswith("context_"):
        raise ValueError("报告文件名不合法")
    return name


def read_report(name: str) -> dict:
    name = _check_report_name(name)
    p = analysis_dir() / name
    if not p.exists() or not p.is_file():
        raise ValueError("报告不存在")
    text = p.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_report(text)
    return {"name": name, "date": _report_date(meta, p), "title": _report_title(body, name), "meta": meta,
            "thesis_status": _clean_statuses(meta), "markdown": text, "body": body,
            "size_kb": round(p.stat().st_size / 1024.0, 1),
            "updated_at": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")}


def delete_report(name: str) -> None:
    name = _check_report_name(name)
    p = analysis_dir() / name
    if not p.exists() or not p.is_file():
        raise ValueError("报告不存在")
    p.unlink()


class HoldingAnalysisService:
    """导出上下文 + 读写报告；不写数据库、不调模型、不生成提醒。"""

    def __init__(self, valuation_service: ValuationService, alert_service: AlertService):
        self.valuation = valuation_service
        self.alerts = alert_service

    def export_context(self, db, today: date | None = None) -> dict:
        today = today or self.alerts._today_fn()
        snapshot = self.valuation.snapshot(db, today=today)
        alert_snap = self.alerts.snapshot(db, today=today)
        tmap = self.alerts.theses_map(db)
        thesis_dicts = []
        for it in snapshot.get("items") or []:
            code = it["code"]
            m = tmap.get(code) or {}
            thesis_dicts.append({
                "code": code,
                "buy_reason": m.get("buy_reason"), "sell_conditions": m.get("sell_conditions"),
                "target_price": m.get("target_price"), "valuation_range": m.get("valuation_range"),
                "target_weight": m.get("target_weight"),
                "target_weight_pct": round(float(m["target_weight"]) * 100.0, 2) if m.get("target_weight") is not None else None,
                "updated_at": None,
            })
        ctx = build_context(
            snapshot=snapshot, alert_snapshot=alert_snap, theses=thesis_dicts,
            dividend_events=self.alerts._dividends(), today=today,
        )
        d = analysis_dir()
        md_path = d / f"context_{today.isoformat()}.md"
        json_path = d / f"context_{today.isoformat()}.json"
        markdown = render_context_markdown(ctx)
        md_path.write_text(markdown, encoding="utf-8")
        json_path.write_text(json.dumps(ctx, ensure_ascii=False, indent=2), encoding="utf-8")
        report_name = f"report_{today.isoformat()}.md"
        prompt = build_agent_prompt(today.isoformat(), f"data/analysis/{report_name}")
        return {
            "date": today.isoformat(),
            "context_rel": f"data/analysis/{md_path.name}",
            "json_rel": f"data/analysis/{json_path.name}",
            "report_rel": f"data/analysis/{report_name}",
            "report_name": report_name,
            "prompt": prompt,
            "markdown": markdown,
            "items": len(ctx.get("holdings") or []),
            "alerts": len(ctx.get("open_alerts") or []),
            "warnings": ctx.get("warnings") or [],
        }


STALE_REVIEW_DAYS = 45


def pending_tasks(db, alert_service: AlertService, today: date | None = None) -> dict:
    """待分析任务清单（不联网，DB + 本地报告派生）：未处理提醒、临近再平衡日、缺逻辑档案/成本/复核、待确认提案、数据缺口。"""
    today = today or alert_service._today_fn()
    ac = alert_service.snapshot(db, today=today)
    tasks: list[dict] = []
    for a in ac.get("alerts") or []:
        if a.get("status") == "acked":
            continue
        tasks.append({
            "type": "alert", "priority": "high" if a.get("severity") == "P0" else "normal",
            "ref": f"alert:{a.get('id')}", "code": a.get("code"), "title": a.get("title"),
            "detail": f"未处理 {a.get('severity')} 提醒（{a.get('rule_label')}）",
        })
    try:
        nr = date.fromisoformat(str(ac.get("next_rebalance")))
        days_to = (nr - today).days
        if days_to <= 7:
            tasks.append({
                "type": "rebalance", "priority": "high" if days_to <= 1 else "normal",
                "ref": f"rebalance:{nr.isoformat()}", "code": None,
                "title": f"季度再平衡日 {nr.isoformat()}（{'今天' if days_to == 0 else f'{days_to} 天后'}）",
                "detail": "按政策清单复核；到再平衡日打开提醒中心查看动作清单",
            })
    except Exception:
        pass
    holdings = list(db.scalars(select(Holding).order_by(Holding.id.asc())).all())
    tmap = alert_service.theses_map(db)
    reports = list_reports()
    latest = latest_thesis_statuses(reports)
    for h in holdings:
        t = tmap.get(h.code) or {}
        filled = bool(any(t.get(k) is not None for k in ("buy_reason", "sell_conditions", "target_price",
                                                        "valuation_range", "target_weight")))
        if not filled:
            tasks.append({
                "type": "thesis_missing", "priority": "normal", "ref": f"thesis:{h.code}", "code": h.code,
                "title": f"{h.name} {h.code} 未填逻辑档案",
                "detail": "没有买入理由/卖出条件，分析只能把逻辑状态标 unknown",
            })
        if h.cost_price is None:
            tasks.append({
                "type": "cost_missing", "priority": "low", "ref": f"cost:{h.code}", "code": h.code,
                "title": f"{h.name} {h.code} 未填成本价", "detail": "无法计算持仓盈亏/盈亏比例",
            })
        st = latest.get(h.code)
        if not st:
            tasks.append({
                "type": "review_missing", "priority": "low", "ref": f"review:{h.code}", "code": h.code,
                "title": f"{h.name} {h.code} 尚无 AI 复核记录", "detail": "运行持仓分析并 report submit",
            })
        else:
            try:
                age = (today - date.fromisoformat(str(st.get("date")))).days
                if age > STALE_REVIEW_DAYS:
                    tasks.append({
                        "type": "review_stale", "priority": "low", "ref": f"review:{h.code}", "code": h.code,
                        "title": f"{h.name} {h.code} 上次复核是 {st.get('date')}（{age} 天前）",
                        "detail": f"最近状态：{st.get('label')}",
                    })
            except Exception:
                pass
    pending = db.scalar(select(func.count()).select_from(Proposal).where(Proposal.status == "pending")) or 0
    if pending:
        tasks.append({
            "type": "proposal_pending", "priority": "normal", "ref": "proposals", "code": None,
            "title": f"{pending} 条待确认提案", "detail": "在「持仓分析」页查看 diff 并采纳或拒绝",
        })
    for w in ac.get("warnings") or []:
        tasks.append({"type": "data_gap", "priority": "low", "ref": "policy", "code": None,
                      "title": "数据缺口", "detail": w})
    return {
        "today": today.isoformat(), "next_rebalance": ac.get("next_rebalance"), "count": len(tasks),
        "tasks": tasks, "hint": "python -m app.cli context --out；按 holdings-review skill 分析后 python -m app.cli report submit <file>",
    }
