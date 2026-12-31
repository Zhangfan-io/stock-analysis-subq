# -*- coding: utf-8 -*-
"""优等生策略（固定 N 只 · 持有不变 · 实际分红按市值再投 · 长期持有）—— 纯函数回测引擎。

规则
----
- 起点（首个交易日）：把初始资金**等权**买入清单里的 N 只股票（收盘价 + 滑点，含佣金/过户费，份额允许小数；
  可设 ``industry_cap`` 限制单行业初始权重上限）。默认不设整手约束——「假设」型长期持有策略。
- **N 持有不变**：买入后不换股、不做再平衡（除非显式开启 ``rebalance_per_year``），权重随涨跌漂移。
- **实际分红，按市值再投**：传入的行情是**前复权**价 + ``dividend_events``（code → 事件表：除权除息日、每股税前现金、
  每股送转）。引擎先用事件把前复权价还原成不复权价，在除权除息日按实际每股分红/送转入账，红利税按持有期
  （≤30 天 20%、≤1 年 10%、>1 年 0%）；现金分红按 ``reinvest_target`` 再投：``all_by_mv``（默认，按当时各持仓市值占比
  买入全部持仓）/ ``same_stock``（再买本股）/ ``cash``（留现金）。没有事件表的股票视为不分红。
- **可选出退 / 风控规则**（默认都不启用）：
  - ``stock_trailing_stop_pct``：**个股移动止盈**——某只持仓自其持有期最高收盘价回撤 ≥ 该比例 → 卖出该股，钱留现金；
  - ``trailing_stop_pct``：组合级移动止盈（组合净值自最高回撤 ≥ 该比例 → 全部清仓转现金）；
  - ``take_profit_pct`` + ``take_profit_fraction``：组合整体累计收益达到阈值 → 卖出该比例的每只持仓（1=全清，0.5=卖一半）；
  - ``rebalance_per_year``：1/2/4/12 次/年 等权再平衡（卖强买弱回到等权，不计费）。
- 输出：逐日净值 ``daily``、抽稀曲线 ``curve``、逐股 ``details``（含实际分红 → 可排「优等生」）、``reinvests``、
  ``stock_exits``、``exit_events``、``rebalances``、``metrics``。
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from app.services import dividends, portfolio_curve

STRATEGY_NAME = "best_student"
BEST_STUDENT_KEYS = ("hold_years", "reinvest_target", "commission_rate", "commission_min", "transfer_rate", "slippage",
                     "stamp_old", "stamp_new", "take_profit_pct", "take_profit_fraction", "trailing_stop_pct",
                     "rebalance_per_year", "stock_trailing_stop_pct", "stock_trailing_min_gain", "industry_cap")
_FLOAT_FIELDS = {"hold_years", "commission_rate", "commission_min", "transfer_rate", "slippage", "stamp_old",
                 "stamp_new", "take_profit_pct", "take_profit_fraction", "trailing_stop_pct",
                 "stock_trailing_stop_pct", "stock_trailing_min_gain", "industry_cap"}
_INT_FIELDS = {"rebalance_per_year"}
REINVEST_TARGETS = ("all_by_mv", "same_stock", "cash")
INDUSTRY_MAP_PATH = Path(__file__).resolve().parents[2] / "data" / "stock_industry.csv"


def load_industry_map(path: str | Path | None = None) -> dict[str, str]:
    """code → 申万一级行业（data/stock_industry.csv：code,industry）；文件不存在返回空字典。"""
    p = Path(path) if path else INDUSTRY_MAP_PATH
    if not p.exists():
        return {}
    df = pd.read_csv(p, dtype={"code": str})
    df["code"] = df["code"].str.zfill(6)
    return dict(zip(df["code"], df["industry"].fillna("其他")))


@dataclass(frozen=True)
class BestStudentParams:
    hold_years: float = 10.0                 # 持有年限（仅当未显式给结束日时用来算结束日；引擎只看实际日期区间）
    reinvest_target: str = "all_by_mv"       # 分红现金去向：all_by_mv / same_stock / cash
    commission_rate: float = 0.00025         # 建仓/卖出佣金率
    commission_min: float = 5.0              # 最低佣金
    transfer_rate: float = 0.00001           # 过户费率
    slippage: float = 0.0005                 # 单边滑点（建仓与卖出；分红再投/再平衡不计滑点费用）
    stamp_old: float = 0.001                 # 卖出印花税：2023-08-28 前 0.1%
    stamp_new: float = 0.0005                # 卖出印花税：2023-08-28 起 0.05%
    stamp_switch: str = "2023-08-28"
    take_profit_pct: float | None = None     # 组合整体累计收益 >= 该值（0.5 = +50%）→ 按 take_profit_fraction 卖出
    take_profit_fraction: float = 1.0        # 止盈卖出比例：1 = 全部清仓转现金；0.5 = 只卖一半
    trailing_stop_pct: float | None = None   # 组合级移动止盈：组合净值自历史最高回撤 >= 该值 → 全部清仓转现金
    rebalance_per_year: int = 0              # 定期等权再平衡：0=不再平衡；1 / 2 / 4 / 12 次每年
    stock_trailing_stop_pct: float | None = None  # 个股移动止盈：个股自持有期最高收盘回撤 >= 该值 → 卖出该股（钱留现金）
    stock_trailing_min_gain: float = 0.0     # 个股移动止盈的激活门槛：个股最高收盘涨幅 >= 该值后才启用（默认 0 = 有过浮盈即可）
    industry_cap: float | None = None        # 单行业初始权重上限（需提供 industries 映射；None=等权不限）


def validate_params(p: BestStudentParams) -> None:
    if not (0 < p.hold_years <= 50):
        raise ValueError("hold_years 持有年限须在 (0, 50] 之间")
    if p.commission_rate < 0 or p.commission_min < 0 or p.transfer_rate < 0 or p.slippage < 0:
        raise ValueError("费率/滑点不能为负")
    if p.stamp_old < 0 or p.stamp_new < 0:
        raise ValueError("印花税不能为负")
    if p.take_profit_pct is not None and not (0 < p.take_profit_pct <= 20):
        raise ValueError("take_profit_pct 组合止盈阈值须在 (0, 20] 之间（0.5 = 整体浮盈 50% 止盈）")
    if not (0 < p.take_profit_fraction <= 1.0):
        raise ValueError("take_profit_fraction 止盈卖出比例须在 (0, 1] 之间（1 = 全部清仓）")
    if p.trailing_stop_pct is not None and not (0 < p.trailing_stop_pct <= 0.9):
        raise ValueError("trailing_stop_pct 移动止盈回撤阈值须在 (0, 0.9] 之间（0.2 = 从最高点回撤 20% 清仓）")
    if p.stock_trailing_stop_pct is not None and not (0 < p.stock_trailing_stop_pct <= 0.9):
        raise ValueError("stock_trailing_stop_pct 个股移动止盈回撤阈值须在 (0, 0.9] 之间（0.2 = 个股自高点回撤 20% 卖出）")
    if not (0 <= p.stock_trailing_min_gain <= 5.0):
        raise ValueError("stock_trailing_min_gain 个股移动止盈激活门槛须在 [0, 5] 之间（0 = 有过浮盈即可，0.3 = 最高涨过 30% 才启用）")
    if int(p.rebalance_per_year) not in (0, 1, 2, 4, 12):
        raise ValueError("rebalance_per_year 仅支持 0（不再平衡）/ 1 / 2 / 4 / 12")
    if p.reinvest_target not in REINVEST_TARGETS:
        raise ValueError("reinvest_target 仅支持 all_by_mv（按市值占比再投全部持仓）/ same_stock（再投本股）/ cash（留现金）")
    if p.industry_cap is not None and not (0 < p.industry_cap <= 1.0):
        raise ValueError("industry_cap 单行业权重上限须在 (0, 1] 之间，例如 0.15 = 单行业最多 15%")


def params_from_mapping(raw: Mapping | None) -> BestStudentParams:
    """dict / 表单字符串 → BestStudentParams；未知字段直接报错（避免拼错悄悄用默认值）。"""
    if raw is None:
        return BestStudentParams()
    unknown = sorted(set(raw.keys()) - set(BestStudentParams.__dataclass_fields__.keys()))
    if unknown:
        raise ValueError("未知的优等生策略参数: " + ", ".join(unknown))
    kwargs: dict = {}
    for k, v in raw.items():
        if v is None:
            continue
        try:
            if k in _FLOAT_FIELDS:
                kwargs[k] = float(v)
            elif k in _INT_FIELDS:
                kwargs[k] = int(float(v))
            else:
                kwargs[k] = str(v).strip()          # reinvest_target / stamp_switch 等字符串字段
        except (TypeError, ValueError):
            raise ValueError(f"优等生策略参数 {k} 的值无法解析: {v!r}") from None
    return BestStudentParams(**kwargs)


def _align(histories: dict[str, pd.DataFrame], codes: list[str], lo_d: np.datetime64, hi_d: np.datetime64):
    prep, pieces = {}, []
    for c in codes:
        df = histories[c]
        raw = df["日期"]
        days = (raw.to_numpy(dtype="datetime64[ns]").astype("datetime64[D]") if getattr(raw.dtype, "kind", "") == "M"
                else pd.to_datetime(raw).to_numpy(dtype="datetime64[ns]").astype("datetime64[D]"))
        cl = pd.to_numeric(df["收盘"], errors="coerce").to_numpy(dtype=float)
        order = np.argsort(days, kind="stable")
        days, cl = days[order], cl[order]
        keep = np.ones(len(days), dtype=bool)
        if len(days) > 1:
            keep[:-1] = days[:-1] != days[1:]
        days, cl = days[keep], cl[keep]
        m = (days >= lo_d) & (days <= hi_d) & np.isfinite(cl) & (cl > 0)
        if not m.any():
            continue
        prep[c] = (days[m], cl[m])
        pieces.append(days[m])
    if not pieces:
        return None, None, []
    calendar = np.unique(np.concatenate(pieces))
    codes2 = [c for c in codes if c in prep]
    C = np.full((len(calendar), len(codes2)), np.nan)
    for j, c in enumerate(codes2):
        days, cl = prep[c]
        C[np.searchsorted(calendar, days), j] = cl
    return calendar, C, codes2


def _reinvest_day_mask(calendar: np.ndarray, per_year: int) -> np.ndarray:
    """每个周期（季/半年/年/月）的最后一个交易日标记；末日不触发。"""
    s = pd.Series(pd.DatetimeIndex(calendar))
    if per_year == 12:
        bucket = s.dt.year * 12 + s.dt.month
    elif per_year == 4:
        bucket = s.dt.year * 4 + ((s.dt.month - 1) // 3)
    elif per_year == 2:
        bucket = s.dt.year * 2 + ((s.dt.month - 1) // 6)
    else:
        bucket = s.dt.year
    b = bucket.to_numpy()
    mask = np.zeros(len(b), dtype=bool)
    mask[:-1] = b[:-1] != b[1:]
    return mask


def initial_weights(codes: list[str], valid: np.ndarray, industries: Mapping[str, str] | None,
                    industry_cap: float | None) -> np.ndarray:
    """初始权重：默认等权；给了 industry_cap 时按行业做上限封顶（超出上限的行业权重按上限封顶，余量均分给其余股票）。"""
    n = len(codes)
    w = np.where(valid, 1.0 / max(int(valid.sum()), 1), 0.0)
    if industry_cap is None or not industries:
        return w
    ind = np.array([industries.get(c, "其他") for c in codes])
    valid_idx = np.where(valid)[0]
    n_ind = len({ind[i] for i in valid_idx})
    if n_ind and industry_cap * n_ind < 1.0 - 1e-9:
        raise ValueError(f"industry_cap={industry_cap} 过小：{n_ind} 个行业每个都封顶也凑不满 100%"
                         f"（至少需要 {1.0 / n_ind:.3f}）")
    w = np.zeros(n)
    capped: set[str] = set()
    while True:
        free = [i for i in valid_idx if ind[i] not in capped]
        # 已封顶行业固定为 cap（行业内等权）
        for k in capped:
            members = [i for i in valid_idx if ind[i] == k]
            if members:
                w[members] = industry_cap / len(members)
        remaining = 1.0 - industry_cap * len(capped)
        if not free:
            break
        each = remaining / len(free)
        over = sorted({ind[i] for i in free if sum(1 for j in free if ind[j] == ind[i]) * each > industry_cap + 1e-12})
        if not over:
            for i in free:
                w[i] = each
            break
        capped.update(over)
    return w


def _empty_result(initial_capital: float, params: BestStudentParams, reason: str = "无可用行情") -> dict:
    return {
        "strategy": STRATEGY_NAME, "params": asdict(params), "dates": [], "daily": [], "curve": [],
        "curve_granularity": "day", "curve_points_total": 0, "trades": [], "reinvests": [], "stock_exits": [],
        "exit_events": [], "rebalances": [], "details": [],
        "metrics": {"initial_capital": initial_capital, "final_capital": initial_capital, "final_return_pct": 0.0,
                    "max_drawdown_pct": None, "trough_date": None, "positions_n": 0, "win_rate_pct": None,
                    "best_position": None, "worst_position": None, "cash_pct": 100.0,
                    "dividend_total": 0.0, "dividend_reinvested_pct": 0.0, "n_reinvests": 0,
                    "n_buy_trades": 0, "fees_total": 0.0, "n_exit_events": 0, "n_stock_exits": 0, "n_rebalances": 0,
                    "first_exit": None, "error": reason},
        "cancelled": False,
    }


def run_best_student_portfolio(
    histories: dict[str, pd.DataFrame],
    *,
    start_date,
    end_date,
    initial_capital: float = 1_000_000.0,
    params: BestStudentParams | None = None,
    names: dict[str, str] | None = None,
    scores: dict[str, float] | None = None,
    curve_granularity: str = "auto",
    cancel_requested: Callable[[], bool] | None = None,
    dividend_events: dict[str, pd.DataFrame] | None = None,
    qfq_anchor=None,
    industries: Mapping[str, str] | None = None,
) -> dict:
    """优等生策略回测：等权（或行业上限权重）买入全部给定股票 → 不换仓 → 实际分红按规则再投 → 到期盯市。

    ``histories`` 收盘价应为**前复权**；``dividend_events``（code → 事件表：ex_date / cash_per_share / bonus_per_share）
    提供了就用事件还原不复权价并派息，没给/该股没事件则视为不分红（等价于只用价格）。
    ``qfq_anchor`` 是前复权基准日（缺省 = 传入序列最后一天；截取片段回测时应传抓数当天/最新交易日）。
    """
    p = params or BestStudentParams()
    validate_params(p)
    if initial_capital <= 0 or not math.isfinite(initial_capital):
        raise ValueError("initial_capital 初始资金须 > 0")
    names = names or {}
    scores = scores or {}
    codes = [c for c in histories if histories.get(c) is not None and len(histories[c]) > 0]
    if not codes:
        return _empty_result(initial_capital, p)
    lo_d, hi_d = np.datetime64(start_date, "D"), np.datetime64(end_date, "D")
    calendar, C, codes = _align(histories, codes, lo_d, hi_d)
    if calendar is None:
        return _empty_result(initial_capital, p)
    T, N = C.shape
    iso: list[str] = [str(d) for d in calendar]
    cal_index = pd.DatetimeIndex(calendar)
    cal_int = calendar.astype("int64")
    anchor_ts = pd.Timestamp(qfq_anchor) if qfq_anchor is not None else cal_index[-1]

    # 实际分红：前复权价 → 不复权价，并把除权除息事件映射到交易日（只认窗口内、首日之后的）
    ev_at: dict[int, list] = {}
    if dividend_events:
        for j, code in enumerate(codes):
            ev = dividend_events.get(code)
            if ev is None or len(ev) == 0:
                continue
            ser = pd.Series(C[:, j], index=cal_index)
            raw = dividends.reconstruct_raw(ser, ev, anchor=anchor_ts)
            C[:, j] = raw.reindex(cal_index).to_numpy()
            ev2 = ev[pd.to_datetime(ev["ex_date"]) <= anchor_ts]
            for r in ev2.itertuples(index=False):
                pos = int(np.searchsorted(calendar, np.datetime64(pd.Timestamp(r.ex_date).normalize()), side="left"))
                if 0 < pos < T and (float(r.cash_per_share) > 0 or float(r.bonus_per_share) > 0):
                    ev_at.setdefault(pos, []).append((j, float(r.cash_per_share), float(r.bonus_per_share)))

    # 建仓：初始权重（等权 / 行业上限封顶），起点收盘价 + 滑点 + 佣金/过户费
    first = C[0].copy()
    valid = np.isfinite(first) & (first > 0)
    n_ok = int(valid.sum())
    if n_ok == 0:
        return _empty_result(initial_capital, p)
    w_init = initial_weights(codes, valid, industries, p.industry_cap)
    fill = first * (1 + p.slippage)
    alloc = initial_capital * w_init                        # 每只股票分配的资金（含费用）
    shares = np.zeros(N)
    raw_sh = np.divide(alloc, fill * (1 + p.commission_rate + p.transfer_rate), out=np.zeros(N), where=valid)
    fee_i = np.where(valid, np.maximum(p.commission_min, p.commission_rate * raw_sh * fill) + p.transfer_rate * raw_sh * fill, 0.0)
    shares = np.where(valid, (alloc - fee_i) / np.where(valid, fill, 1.0), 0.0)
    cost0 = shares * np.where(valid, fill, 0.0)
    fees_total = float(fee_i.sum())
    cash = float(initial_capital - cost0.sum() - fees_total)
    last_close = np.where(valid, first, np.nan)
    peak_px = np.where(valid, first, np.nan)                # 个股持有期最高收盘（个股移动止盈用）
    init_shares = shares.copy()
    div_recv = np.zeros(N)                                  # 各股归属的到手分红（按再投规则归属）
    div_gross_total = 0.0
    div_tax_total = 0.0
    div_net_total = 0.0
    div_reinvested_total = 0.0
    trades = [{"date": iso[0], "code": codes[i], "name": names.get(codes[i], codes[i]), "side": "buy", "reason": "entry",
               "price": float(round(float(fill[i]), 4)), "shares": float(round(float(shares[i]), 4)),
               "amount": float(round(float(shares[i] * fill[i]), 2))} for i in np.nonzero(valid)[0]]
    reinvests: list[dict] = []
    stock_exits: list[dict] = []
    exit_events: list[dict] = []
    rebalances: list[dict] = []
    daily_rows = []
    rebal_mask = _reinvest_day_mask(calendar, int(p.rebalance_per_year)) if int(p.rebalance_per_year) in (1, 2, 4, 12) else None
    switch_d = np.datetime64(p.stamp_switch, "D")
    cancelled = False
    exited = False
    tp_done = False
    peak_equity = float(initial_capital)
    n_stock_exits = 0

    def _sell_fee(gross: float, day) -> float:
        stamp = p.stamp_new if day >= switch_d else p.stamp_old
        return max(p.commission_min, p.commission_rate * gross) + p.transfer_rate * gross + stamp * gross

    for t in range(T):
        if cancel_requested is not None and cancel_requested():
            cancelled = True
            break
        c = C[t]
        has = np.isfinite(c)
        last_close = np.where(has, c, last_close)
        mv_vec = shares * last_close
        mv = float(np.nansum(mv_vec))
        equity_pre = mv + cash

        if exited:                                     # 已清仓：全部是现金，拿到期
            daily_rows.append((iso[t], cash, 0.0, cash))
            continue

        # ── (0) 实际分红：除权除息日按每股现金/送转入账（红利税按持有期），现金按 reinvest_target 再投 ──
        if t in ev_at:
            own_net: dict[int, float] = {}
            for n, D, b in ev_at[t]:
                sh = shares[n]
                if sh <= 0:
                    continue
                gross = float(sh) * D
                tax = dividends.dividend_tax_rate(int(cal_int[t] - cal_int[0]))
                net = gross * (1.0 - tax)
                if b > 0:
                    shares[n] = sh * (1.0 + b)                # 送转：股数增加，钱不到账
                div_gross_total += gross
                div_tax_total += gross * tax
                if gross > 0:
                    div_net_total += net
                    own_net[n] = own_net.get(n, 0.0) + net
                    if p.reinvest_target == "cash":
                        cash += net
                        div_recv[n] += net
            if p.reinvest_target in ("all_by_mv", "same_stock") and own_net:
                mv_vec = shares * last_close
                mv = float(np.nansum(mv_vec))
                pool = 0.0
                if p.reinvest_target == "same_stock":
                    for n, net in own_net.items():
                        px = last_close[n]
                        if px > 0 and np.isfinite(px):
                            shares[n] = shares[n] + net / px
                            div_recv[n] += net
                            pool += net
                elif mv > 0:
                    pool = float(sum(own_net.values()))
                    weights = mv_vec / mv
                    shares = shares + np.where(weights * pool > 0, weights * pool / last_close, 0.0)
                    div_recv = div_recv + weights * pool
                div_reinvested_total += pool
                if pool > 0:
                    reinvests.append({"date": iso[t], "cash": float(round(pool, 2)),
                                      "portfolio_value_after": float(round(float(np.nansum(shares * last_close)) + cash, 2))})
            mv_vec = shares * last_close
            mv = float(np.nansum(mv_vec))
            equity_pre = mv + cash

        # ── (0b) 个股移动止盈（盈利保护型，不割肉）：个股最高收盘涨幅 >= min_gain 后启用；
        #        自最高收盘回撤 >= D 且当前仍高于建仓价 → 卖出该股，钱留现金；跌破建仓价（浮亏）不触发 ──
        if p.stock_trailing_stop_pct is not None:
            held_now = (shares > 0) & has
            if held_now.any():
                peak_px = np.where(held_now, np.fmax(peak_px, np.where(has, c, np.nan)), peak_px)
                active_trail = held_now & np.isfinite(peak_px) & (peak_px >= fill * (1.0 + p.stock_trailing_min_gain) - 1e-9)
                trig = (active_trail & (last_close <= peak_px * (1.0 - p.stock_trailing_stop_pct) + 1e-9)
                        & (last_close > fill))
                if trig.any():
                    for n in np.nonzero(trig)[0]:
                        sh = float(shares[n])
                        px = float(last_close[n]) * (1.0 - p.slippage)
                        amt = sh * px
                        fee = _sell_fee(amt, calendar[t])
                        net = amt - fee
                        cash += net
                        fees_total += fee
                        trades.append({"date": iso[t], "code": codes[n], "name": names.get(codes[n], codes[n]), "side": "sell",
                                       "reason": "stock_trailing_stop", "price": float(round(px, 4)),
                                       "shares": float(round(sh, 4)), "amount": float(round(amt, 2)),
                                       "fee": float(round(fee, 2))})
                        stock_exits.append({"date": iso[t], "code": codes[n], "name": names.get(codes[n], codes[n]),
                                            "reason": "stock_trailing_stop", "price": float(round(px, 4)),
                                            "shares": float(round(sh, 4)), "proceeds": float(round(net, 2)),
                                            "peak_price": float(round(float(peak_px[n]), 4)),
                                            "drawdown_pct": float(round((px / float(peak_px[n]) - 1) * 100, 2))})
                        shares[n] = 0.0
                        n_stock_exits += 1
                    mv_vec = shares * last_close
                    mv = float(np.nansum(mv_vec))
                    equity_pre = mv + cash

        # ── (a) 组合整体止盈：累计收益首次达到阈值 → 卖出 take_profit_fraction 比例的每只持仓 ──
        if p.take_profit_pct is not None and not tp_done and equity_pre >= initial_capital * (1 + p.take_profit_pct) - 1e-9:
            frac = float(p.take_profit_fraction)
            gross = float(np.nansum(shares * frac * last_close))
            fee = _sell_fee(gross, calendar[t]) if gross > 0 else 0.0
            cash += gross - fee
            fees_total += fee
            shares = shares * (1 - frac)
            tp_done = True
            mv_vec = shares * last_close
            mv = float(np.nansum(mv_vec))
            equity_pre = mv + cash
            exit_events.append({"date": iso[t], "reason": "take_profit", "threshold_pct": p.take_profit_pct * 100,
                                "fraction": frac, "gross": round(gross, 2), "fee": round(fee, 2),
                                "proceeds": round(gross - fee, 2), "portfolio_return_pct": round((equity_pre / initial_capital - 1) * 100, 2)})
            if frac >= 1.0 - 1e-12:
                shares[:] = 0.0
                exited = True
                daily_rows.append((iso[t], cash, 0.0, cash))
                continue

        # ── (b) 组合级移动止盈：净值自历史最高回撤达到阈值 → 全部清仓转现金 ──
        if p.trailing_stop_pct is not None and equity_pre <= peak_equity * (1 - p.trailing_stop_pct) + 1e-9:
            gross = float(np.nansum(shares * last_close))
            fee = _sell_fee(gross, calendar[t]) if gross > 0 else 0.0
            cash += gross - fee
            fees_total += fee
            shares[:] = 0.0
            exited = True
            exit_events.append({"date": iso[t], "reason": "trailing_stop", "threshold_pct": p.trailing_stop_pct * 100,
                                "fraction": 1.0, "gross": round(gross, 2), "fee": round(fee, 2),
                                "proceeds": round(gross - fee, 2), "portfolio_return_pct": round((cash / initial_capital - 1) * 100, 2)})
            daily_rows.append((iso[t], cash, 0.0, cash))
            continue

        # ── (d) 定期等权再平衡（卖强买弱回到等权；不计费；只对仍持有的股票） ──
        if rebal_mask is not None and rebal_mask[t]:
            held_idx = shares > 0
            n_h = int(held_idx.sum())
            if n_h > 1 and mv > 0:
                target = mv / n_h
                delta = np.where(held_idx, target - mv_vec, 0.0)
                shares = shares + np.where(held_idx, delta / last_close, 0.0)
                mv_vec = shares * last_close
                mv = float(np.nansum(mv_vec))
                rebalances.append({"date": iso[t], "n_holdings": n_h, "portfolio_value": round(mv + cash, 2)})

        equity = mv + cash
        peak_equity = max(peak_equity, equity)
        daily_rows.append((iso[t], equity, mv, cash))
    if cancelled:
        out = _empty_result(initial_capital, p, reason="cancelled")
        out["cancelled"] = True
        return out
    daily = pd.DataFrame(daily_rows, columns=["date", "equity", "market_value", "cash"])
    daily.index = cal_index
    values = daily["equity"].to_numpy()
    mdd = portfolio_curve.max_drawdown_pct(values.tolist())
    trough_idx = int(np.argmin(values))
    trough_date = cal_index[trough_idx].date()
    gran = portfolio_curve.resolve_granularity(len(daily), curve_granularity)
    day_dates = cal_index.date
    sampled = portfolio_curve.sample_dates(list(day_dates), gran, keep={trough_date} | {pd.Timestamp(e["date"]) for e in exit_events})
    val_of = dict(zip(day_dates, values.tolist()))
    curve = [{"date": d.isoformat(), "portfolio_value": round(float(val_of[d]), 2),
              "portfolio_return_pct": round((val_of[d] / initial_capital - 1) * 100, 2)} for d in sampled]

    end_mv_vec = shares * last_close
    details = []
    for i in range(N):
        init_c = float(alloc[i]) if valid[i] else 0.0
        end_mv = float(end_mv_vec[i]) if valid[i] else 0.0
        recv = float(div_recv[i])
        total_ret = ((end_mv + recv) / init_c - 1) * 100 if init_c > 0 else 0.0
        details.append({
            "stock_code": codes[i], "stock_name": names.get(codes[i], codes[i]),
            "status": "completed" if valid[i] else "no_data",
            "composite_score": float(scores.get(codes[i], 1.0)) if isinstance(scores.get(codes[i]), (int, float)) else 1.0,
            "first_buy_date": iso[0] if valid[i] else None,
            "buy_price": float(round(float(fill[i]), 4)) if valid[i] else None,
            "weight_pct": round(100.0 * float(w_init[i]), 4) if valid[i] else 0.0,
            "allocated_capital": round(init_c, 2), "final_capital": round(end_mv + recv, 2),
            "return_pct": round(total_ret, 2),                 # 含实际分红再投的每股总收益（优等生排名用）
            "price_return_pct": round((float(last_close[i]) / float(first[i]) - 1) * 100, 2) if valid[i] and first[i] > 0 else None,
            "dividend_received": round(recv, 2),
            "end_shares": float(round(float(shares[i]), 4)), "end_market_value": round(end_mv, 2),
            "end_close": float(round(float(last_close[i]), 4)) if np.isfinite(last_close[i]) else None,
            "max_levels": 1, "n_buys": 1, "n_exits": 0, "signal": "优等生", "error": None,
        })
    ok = [d for d in details if d["status"] == "completed"]
    win_rate = round(100.0 * sum(1 for d in ok if d["return_pct"] > 0) / len(ok), 1) if ok else None
    best = max(ok, key=lambda d: d["return_pct"]) if ok else None
    worst = min(ok, key=lambda d: d["return_pct"]) if ok else None
    final_equity = float(values[-1])
    years = max((cal_index[-1] - cal_index[0]).days, 1) / 365.25
    ret_series = pd.Series(values, index=cal_index).pct_change().dropna()
    ann_vol = float(ret_series.std() * np.sqrt(242)) if len(ret_series) > 1 else 0.0
    cagr = (final_equity / initial_capital) ** (1 / years) - 1 if final_equity > 0 else -1.0
    metrics = {
        "initial_capital": float(initial_capital), "final_capital": round(final_equity, 2),
        "final_return_pct": round((final_equity / initial_capital - 1) * 100, 2),
        "cagr_pct": round(cagr * 100, 2), "ann_vol_pct": round(ann_vol * 100, 2),
        "sharpe": round((cagr / ann_vol), 2) if ann_vol > 0 else None,
        "max_drawdown_pct": mdd, "trough_date": trough_date.isoformat(), "years": round(years, 2),
        "positions_n": len(ok), "win_rate_pct": win_rate,
        "best_position": {"stock_code": best["stock_code"], "stock_name": best["stock_name"], "return_pct": best["return_pct"]} if best else None,
        "worst_position": {"stock_code": worst["stock_code"], "stock_name": worst["stock_name"], "return_pct": worst["return_pct"]} if worst else None,
        "cash_pct": round(float(cash) / final_equity * 100, 4) if final_equity > 0 else 0.0,
        "dividend_total": round(div_net_total, 2),
        "dividend_reinvested_pct": round(div_reinvested_total / initial_capital * 100, 2),
        "dividend_reinvested_total": round(div_reinvested_total, 2),
        "dividend_gross_total": round(div_gross_total, 2), "dividend_tax_total": round(div_tax_total, 2),
        "reinvest_target": p.reinvest_target,
        "n_reinvests": len(reinvests), "n_buy_trades": len(trades), "fees_total": round(fees_total, 2),
        "n_stock_exits": n_stock_exits, "stock_trailing_stop_pct": p.stock_trailing_stop_pct,
        "industry_cap": p.industry_cap,
        "n_exit_events": len(exit_events), "n_rebalances": len(rebalances),
        "first_exit": exit_events[0] if exit_events else None,
        "error": None,
    }
    return {
        "strategy": STRATEGY_NAME, "params": asdict(p), "dates": iso,
        "daily": [{"date": d, "equity": round(float(e), 2), "market_value": round(float(m), 2), "cash": round(float(c), 2)}
                  for d, e, m, c in daily_rows],
        "curve": curve, "curve_granularity": gran, "curve_points_total": len(daily),
        "trades": trades, "reinvests": reinvests, "stock_exits": stock_exits, "exit_events": exit_events,
        "rebalances": rebalances, "details": details, "metrics": metrics, "cancelled": False,
    }
