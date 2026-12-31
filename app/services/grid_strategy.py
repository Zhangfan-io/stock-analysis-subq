# -*- coding: utf-8 -*-
"""网格 + 倍投 + 目标止盈（永不割肉）组合回测引擎（纯函数，无网络、无数据库）。

规则（默认参数）
----------------
- 每只股票以进入日收盘价为锚 ``A``，分 ``K`` 层向下买入：第 k 层触发价 ``B_k = A * (1-g)^k``，
  第 k 层金额 = ``unit * mult^k``（倍投 1:2:4:8），单股累计成本硬上限 = ``single_cap * 初始资金``。
- ``unit = min(single_cap / Σmult^k, init_exposure / N) * 初始资金``：N 较大时首层被摊薄。
- **买入不止盈**：跌到哪层买哪层；买过的那层不再重复买。
- **整体止盈才卖**：持仓的「浮动收益率」= (现价 / 含费均价 - 1) 首次达到 ``take_profit``（默认 50%）时，
  当日最高价 >= 含费均价 * (1 + take_profit) 即以该价整笔卖出（T+1：当日买入不可当日卖）。
  **被套、浮盈不足阈值、时间再久都不卖**（``take_profit=None`` 即永不卖出）。
- 卖出后 ``after_exit='reenter'``：以卖出价为新锚，等价格回落到新锚再开始新一轮；``'retire'``：不再买。
- 成交：日线限价单近似（最低 <= 触发价买入，最高 >= 止盈价卖出），100 股整手，现金不足按整手部分成交；
  佣金（含最低 5 元）、过户费、印花税（2023-08-28 前 0.1% / 之后 0.05%）、滑点均可配。
- 同一天多只股票触发买入而现金不足：层级越深越优先，其次评分高->低、代码升序。

性能：日期在进入循环前一次性转成 numpy ``datetime64[D]`` 整数天做 ``searchsorted`` 对齐；
每日只维护持仓聚合（``tot_shares/tot_cost``），不再对 (N,K) 矩阵反复求和；282 只 × 1200 天约 2 秒。
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import date

import numpy as np
import pandas as pd

from app.services import portfolio_curve

STRATEGY_NAME = "grid_target"
AFTER_EXIT_MODES = ("reenter", "retire")
_EMPTY_SERIES = pd.Series(dtype=float)


@dataclass(frozen=True)
class GridParams:
    grid_gap: float = 0.05            # 网格间距 g
    grid_levels: int = 4              # 层数 K（含首层）
    mult: float = 2.0                 # 倍投倍数（1 = 等额加仓）
    single_cap: float = 0.05          # 单股成本上限（占初始资金）
    init_exposure: float = 0.50       # 目标初始仓位
    max_exposure: float = 0.95        # 总仓位上限（现金底线 = 1 - max_exposure）
    take_profit: float | None = 0.50  # 整体浮盈止盈阈值；None = 永不卖出
    after_exit: str = "reenter"       # reenter | retire
    lot: int = 100
    commission_rate: float = 0.00025
    commission_min: float = 5.0
    transfer_rate: float = 0.00001
    stamp_old: float = 0.001
    stamp_new: float = 0.0005
    stamp_switch: str = "2023-08-28"
    slippage: float = 0.0005
    allow_partial_fill: bool = True


_PARAM_FIELDS = set(GridParams.__dataclass_fields__.keys())
# 可从请求/表单平铺传入的字段（与 GridParams 同名）
GRID_PAYLOAD_KEYS = tuple(GridParams.__dataclass_fields__.keys())
_FLOAT_FIELDS = {"grid_gap", "mult", "single_cap", "init_exposure", "max_exposure", "take_profit",
                 "commission_rate", "commission_min", "transfer_rate", "stamp_old", "stamp_new", "slippage"}
_INT_FIELDS = {"grid_levels", "lot"}


def validate_params(p: GridParams) -> None:
    if not (0 < p.grid_gap < 0.5):
        raise ValueError("grid_gap 网格间距须在 (0, 0.5) 之间，例如 0.05 表示每跌 5% 买一层")
    if not (1 <= int(p.grid_levels) <= 10):
        raise ValueError("grid_levels 层数须在 1~10 之间")
    if not (p.mult >= 1.0):
        raise ValueError("mult 倍投倍数须 >= 1（1 表示等额加仓）")
    if not (0 < p.single_cap <= 1.0):
        raise ValueError("single_cap 单股上限须在 (0, 1] 之间，例如 0.05 表示单股最多占初始资金 5%")
    if not (0 < p.init_exposure <= 1.0):
        raise ValueError("init_exposure 初始仓位须在 (0, 1] 之间")
    if not (0 < p.max_exposure <= 1.0):
        raise ValueError("max_exposure 总仓位上限须在 (0, 1] 之间")
    if p.max_exposure < p.init_exposure - 1e-12:
        raise ValueError("max_exposure 总仓位上限不能低于 init_exposure 初始仓位")
    if p.take_profit is not None and not (p.take_profit > 0):
        raise ValueError("take_profit 止盈阈值须 > 0（如 0.5 表示浮盈 50% 才卖），或留空表示永不卖出")
    if p.after_exit not in AFTER_EXIT_MODES:
        raise ValueError("after_exit 仅支持 reenter（止盈后以卖出价为锚重新开始）/ retire（止盈后不再买）")
    if int(p.lot) < 1:
        raise ValueError("lot 每手股数须 >= 1")
    if p.slippage < 0 or p.commission_rate < 0 or p.commission_min < 0 or p.transfer_rate < 0:
        raise ValueError("费率/滑点不能为负")
    if p.stamp_old < 0 or p.stamp_new < 0:
        raise ValueError("印花税不能为负")


def params_from_mapping(raw: Mapping | None) -> GridParams:
    """把请求里的策略参数（dict / 表单字符串）转成 ``GridParams``。

    只认已知字段，未知字段直接报错（避免把参数名拼错却悄悄用默认值）；
    ``take_profit=None`` 表示永不卖出（字段不传才用默认 0.50）。
    """
    if raw is None:
        return GridParams()
    unknown = sorted(set(raw.keys()) - _PARAM_FIELDS)
    if unknown:
        raise ValueError("未知的网格策略参数: " + ", ".join(unknown))
    kwargs: dict = {}
    for k, v in raw.items():
        if v is None and k != "take_profit":
            continue
        try:
            if k in _FLOAT_FIELDS:
                kwargs[k] = None if (k == "take_profit" and v is None) else float(v)
            elif k in _INT_FIELDS:
                kwargs[k] = int(float(v))
            elif k == "allow_partial_fill":
                if isinstance(v, str):
                    kwargs[k] = v.strip().lower() not in {"0", "false", "no", "off", ""}
                else:
                    kwargs[k] = bool(v)
            else:
                kwargs[k] = str(v)
        except (TypeError, ValueError):
            raise ValueError(f"网格策略参数 {k} 的值无法解析: {v!r}") from None
    return GridParams(**kwargs)


def _fee_model(p: GridParams):
    def buy_total(amount: float) -> float:
        return amount + max(p.commission_min, p.commission_rate * amount) + p.transfer_rate * amount

    def sell_net(amount: float, after_switch: bool) -> float:
        stamp = p.stamp_new if after_switch else p.stamp_old
        return amount - max(p.commission_min, p.commission_rate * amount) - p.transfer_rate * amount - stamp * amount

    return buy_total, sell_net


def _empty_result(initial_capital: float, params: GridParams, reason: str = "无可用行情") -> dict:
    return {
        "strategy": STRATEGY_NAME,
        "params": asdict(params),
        "dates": [], "daily": [], "curve": [], "curve_granularity": "day", "curve_points_total": 0,
        "trades": [], "exits": [], "details": [],
        "metrics": {
            "initial_capital": initial_capital, "final_capital": initial_capital, "final_return_pct": 0.0,
            "max_drawdown_pct": None, "trough_date": None, "positions_n": 0, "win_rate_pct": None,
            "best_position": None, "worst_position": None, "cash_pct": 100.0, "avg_exposure_pct": 0.0,
            "max_exposure_pct": 0.0, "avg_holdings": 0.0, "n_buy_trades": 0, "n_exits": 0, "fees_total": 0.0,
            "realized_pnl": 0.0, "unrealized_pnl": 0.0, "stocks_full_stack": 0, "max_single_weight_pct": 0.0,
            "max_single_cost_pct": 0.0, "min_cash_pct": 100.0, "exits_win_rate_pct": None,
            "avg_exit_hold_days": None, "error": reason,
        },
        "cancelled": False,
    }


def _stock_arrays(df: pd.DataFrame, lo_d: np.datetime64, hi_d: np.datetime64):
    """单只股票日线 → 窗口内按日期升序、去重后的 numpy 数组（日期用 datetime64[D]）。"""
    raw = df["日期"]
    days = raw.to_numpy(dtype="datetime64[ns]").astype("datetime64[D]") if getattr(raw.dtype, "kind", "") == "M" \
        else pd.to_datetime(raw).to_numpy(dtype="datetime64[ns]").astype("datetime64[D]")
    o = pd.to_numeric(df["开盘"], errors="coerce").to_numpy(dtype=float)
    h = pd.to_numeric(df["最高"], errors="coerce").to_numpy(dtype=float)
    l = pd.to_numeric(df["最低"], errors="coerce").to_numpy(dtype=float)
    c = pd.to_numeric(df["收盘"], errors="coerce").to_numpy(dtype=float)
    order = np.argsort(days, kind="stable")
    days, o, h, l, c = days[order], o[order], h[order], l[order], c[order]
    keep = np.ones(len(days), dtype=bool)
    if len(days) > 1:
        keep[:-1] = days[:-1] != days[1:]
    days, o, h, l, c = days[keep], o[keep], h[keep], l[keep], c[keep]
    m = (days >= lo_d) & (days <= hi_d)
    return days[m], o[m], h[m], l[m], c[m]


def _same(value: float, default: float = 1.0) -> bool:
    return isinstance(value, (int, float, np.integer, np.floating)) and math.isfinite(float(value))


def run_grid_portfolio(
    histories: dict[str, pd.DataFrame],
    *,
    start_date: date,
    end_date: date,
    initial_capital: float = 1_000_000.0,
    params: GridParams | None = None,
    names: dict[str, str] | None = None,
    scores: dict[str, float] | None = None,
    curve_granularity: str = "auto",
    cancel_requested: Callable[[], bool] | None = None,
) -> dict:
    """按网格+倍投+目标止盈规则逐日仿真。返回 ``daily``（逐日净值）、``curve``（抽稀曲线）、``trades``、``exits``、``details``、``metrics``。"""
    p = params or GridParams()
    validate_params(p)
    if initial_capital <= 0 or not math.isfinite(initial_capital):
        raise ValueError("initial_capital 初始资金须 > 0")
    names = names or {}
    scores = scores or {}
    codes = [c for c in histories if histories.get(c) is not None and len(histories[c]) > 0]
    if not codes:
        return _empty_result(initial_capital, p)

    # ---------- 一次性对齐：numpy 日期天 + searchsorted ----------
    lo_d = np.datetime64(start_date, "D")
    hi_d = np.datetime64(end_date, "D")
    prep: dict[str, tuple] = {}
    pieces = []
    for c in codes:
        days, o, h, l, cl = _stock_arrays(histories[c], lo_d, hi_d)
        if len(days) == 0:
            continue
        prep[c] = (days, o, h, l, cl)
        pieces.append(days)
    if not pieces:
        return _empty_result(initial_capital, p)
    calendar = np.unique(np.concatenate(pieces))          # np.datetime64[D]，升序
    codes = list(prep.keys())
    T, N = len(calendar), len(codes)
    O = np.full((T, N), np.nan)
    H = np.full((T, N), np.nan)
    L = np.full((T, N), np.nan)
    C = np.full((T, N), np.nan)
    for j, c in enumerate(codes):
        days, o, h, l, cl = prep[c]
        rows = np.searchsorted(calendar, days)
        O[rows, j] = o
        C[rows, j] = cl
        H[rows, j] = np.where(np.isnan(h), cl, h)
        L[rows, j] = np.where(np.isnan(l), cl, l)
    del prep
    iso: list[str] = [str(d) for d in calendar]            # 'YYYY-MM-DD' 纯 Python str
    cal_int = calendar.astype("int64")                     # 距 1970-01-01 的天数
    after_switch = calendar >= np.datetime64(p.stamp_switch, "D")
    cal_index = pd.DatetimeIndex(calendar)

    scores_arr = np.array([float(scores[c]) if _same(scores.get(c, None), 1.0) else 1.0 for c in codes])
    name_arr = [names.get(c) or c for c in codes]

    K, g, mult = int(p.grid_levels), float(p.grid_gap), float(p.mult)
    k_arr = np.arange(K)
    w = mult ** k_arr.astype(float)
    unit = min(p.single_cap / float(w.sum()), p.init_exposure / max(N, 1)) * initial_capital
    target_amt = unit * w
    buy_total, sell_net = _fee_model(p)
    tp = None if p.take_profit is None else float(p.take_profit)
    step = 1.0 + p.slippage
    back = 1.0 - p.slippage

    shares = np.zeros((N, K), dtype=np.int64)
    basis = np.zeros((N, K), dtype=float)        # 各层含买入费用的成本
    buy_d = np.full((N, K), -1, dtype=np.int64)
    tot_sh = np.zeros(N, dtype=np.int64)         # = shares.sum(axis=1)，增量维护
    tot_cost = np.zeros(N, dtype=float)          # = basis.sum(axis=1)，增量维护
    anchor = np.zeros(N)
    started = np.zeros(N, dtype=bool)
    active = np.ones(N, dtype=bool)              # retire 后 False
    cooldown_until = np.full(N, -1, dtype=np.int64)  # 止盈卖出后的下一交易日起才可再买
    last_close = np.full(N, np.nan)
    max_slots = np.zeros(N, dtype=np.int64)
    max_cost = np.zeros(N, dtype=float)
    n_buys = np.zeros(N, dtype=np.int64)
    n_exits = np.zeros(N, dtype=np.int64)
    realized = np.zeros(N, dtype=float)
    first_buy_t = np.full(N, -1, dtype=np.int64)       # 历史首次买入（明细展示用，不随止盈清零）
    cycle_first_t = np.full(N, -1, dtype=np.int64)     # 当前这一轮首次买入（算持有天数，止盈后清零）
    last_buy_t = np.full(N, -1, dtype=np.int64)
    first_buy_px = np.zeros(N)
    last_exit_date: list = [None] * N
    last_exit_px = np.zeros(N)
    last_avg_cost = np.zeros(N)

    cash = float(initial_capital)
    trades: list[dict] = []
    exits: list[dict] = []
    daily_rows: list[tuple] = []
    fees_total = 0.0
    day_cols = list(range(K))

    for t in range(T):
        if cancel_requested is not None and cancel_requested():
            out = _empty_result(initial_capital, p, reason="cancelled")
            out["cancelled"] = True
            return out
        c, h, l = C[t], H[t], L[t]
        has = ~np.isnan(c)
        day_iso = iso[t]
        d64 = calendar[t]
        stamp_after = bool(after_switch[t])

        mv_prev = float(np.nansum(tot_sh * last_close))
        equity_prev = cash + mv_prev

        # ---------- 1) 整体止盈：浮盈 >= take_profit 才卖，被套/浮盈不足一律不卖 ----------
        exited_today = np.zeros(N, dtype=bool)
        if tp is not None and tot_sh.any():
            held_mask = tot_sh > 0
            avg_cost = np.divide(tot_cost, tot_sh, out=np.zeros(N), where=held_mask)
            target_px = avg_cost * (1 + tp)
            trig = has & held_mask & (h >= target_px) & (avg_cost > 0)
            if trig.any():
                for n in np.nonzero(trig)[0]:
                    sh = int(tot_sh[n])
                    px = float(target_px[n]) * back
                    amt = sh * px
                    net = sell_net(amt, stamp_after)
                    cost_n = float(tot_cost[n])
                    pnl = net - cost_n
                    cash += net
                    fees_total += amt - net
                    avgc = cost_n / sh
                    ct = int(cycle_first_t[n]) if cycle_first_t[n] >= 0 else int(first_buy_t[n])
                    exit_td = int(cal_int[t] - cal_int[ct])
                    trades.append({
                        "date": day_iso, "code": codes[n], "name": name_arr[n], "side": "sell",
                        "reason": "take_profit", "level": None, "price": float(round(px, 4)), "shares": sh,
                        "amount": float(round(amt, 2)), "fee": float(round(amt - net, 2)), "pnl": float(round(pnl, 2)),
                        "return_pct": float(round(pnl / (net - pnl) * 100, 2)), "partial": False,
                    })
                    exits.append({
                        "code": codes[n], "name": name_arr[n], "exit_date": day_iso,
                        "exit_price": float(round(px, 4)), "avg_cost": float(round(avgc, 4)), "shares": sh,
                        "cost": float(round(cost_n, 2)), "proceeds": float(round(net, 2)),
                        "pnl": float(round(pnl, 2)), "return_pct": float(round(pnl / (net - pnl) * 100, 2)),
                        "hold_days": exit_td, "levels_used": int((shares[n] > 0).sum()),
                        "first_buy_date": iso[ct],
                    })
                    realized[n] += pnl
                    n_exits[n] += 1
                    last_exit_date[n] = day_iso
                    last_exit_px[n] = float(target_px[n])
                    last_avg_cost[n] = avgc
                    shares[n, :] = 0
                    basis[n, :] = 0.0
                    buy_d[n, :] = -1
                    tot_sh[n] = 0
                    tot_cost[n] = 0.0
                    cycle_first_t[n] = -1        # 新一轮从下一次买入重新计持有天数
                    last_buy_t[n] = -1
                    exited_today[n] = True
                    cooldown_until[n] = t + 1
                    if p.after_exit == "reenter":
                        anchor[n] = float(target_px[n])      # 新锚 = 卖出触发价；次日起回落到新锚再买首层
                    else:
                        active[n] = False
                        started[n] = False

        # ---------- 2) 首次进入 / 冷却后重新开始：当日收盘价定锚，收盘价买首层 ----------
        new_entry = (~started) & active & has & (cooldown_until <= t)
        close_entry = np.zeros(N, dtype=bool)
        if new_entry.any():
            anchor[new_entry] = c[new_entry]
            started[new_entry] = True
            close_entry |= new_entry

        # ---------- 3) 买入候选 ----------
        B = anchor[:, None] * (1 - g) ** k_arr[None, :]
        empty = (shares == 0) & has[:, None] & started[:, None] & active[:, None] & (~exited_today[:, None])
        empty &= t >= cooldown_until[:, None]   # 止盈卖出后的下一交易日起才可重新买（reenter）
        cond = empty & (l[:, None] <= B)
        # 首日刚定锚的股票：首层用收盘价单，不走盘中限价（避免用当日最低价买在锚下方）
        if new_entry.any():
            cond &= ~new_entry[:, None]
        cands: list[tuple] = []
        if cond.any():
            for n, k in zip(*np.nonzero(cond)):
                fill = B[n, k] * step
                sh = int(target_amt[k] / (fill * p.lot) + 1e-9) * p.lot
                if sh >= p.lot:
                    cands.append((-(int(k) + 1), -scores_arr[n], codes[n], int(n), int(k), sh, fill, "grid"))
        if close_entry.any():
            for n in np.nonzero(close_entry)[0]:
                fill = c[n] * step
                sh = int(target_amt[0] / (fill * p.lot) + 1e-9) * p.lot
                if sh >= p.lot:
                    cands.append((-1, -scores_arr[n], codes[n], int(n), 0, sh, fill, "entry"))

        # ---------- 4) 执行：现金约束 + 优先级（深层优先，其次评分高->低、代码升序） ----------
        any_buy = False
        if cands:
            cands.sort(key=lambda x: (x[0], x[1], x[2]))
            reserve = (1 - p.max_exposure) * equity_prev
            avail = cash - reserve
            for _, _, _, n, k, sh, fill, kind in cands:
                sh_use, total, partial = sh, buy_total(sh * fill), False
                if total > avail + 1e-9:
                    if not p.allow_partial_fill:
                        continue
                    sh2 = int(avail / (fill * p.lot * (1 + p.commission_rate + p.transfer_rate)) + 1e-9) * p.lot
                    while sh2 >= p.lot:
                        tot2 = buy_total(sh2 * fill)
                        if tot2 <= avail + 1e-9:
                            break
                        sh2 -= p.lot
                    if sh2 < p.lot:
                        continue
                    sh_use, total, partial = sh2, tot2, True
                amt = sh_use * fill
                fee = total - amt
                cash -= total
                avail -= total
                fees_total += fee
                shares[n, k] = sh_use
                basis[n, k] = total
                tot_sh[n] += sh_use
                tot_cost[n] += total
                buy_d[n, k] = t
                n_buys[n] += 1
                any_buy = True
                if cycle_first_t[n] < 0:
                    cycle_first_t[n] = t
                if first_buy_t[n] < 0:
                    first_buy_t[n] = t
                    first_buy_px[n] = float(fill)
                last_buy_t[n] = t
                trades.append({
                    "date": day_iso, "code": codes[n], "name": name_arr[n], "side": "buy",
                    "reason": kind, "level": int(k) + 1, "price": float(round(float(fill), 4)),
                    "shares": int(sh_use), "amount": float(round(float(amt), 2)),
                    "fee": float(round(float(fee), 2)), "pnl": None, "return_pct": None,
                    "partial": bool(partial),
                })

        if any_buy:
            max_slots = np.maximum(max_slots, (shares > 0).sum(axis=1))
            max_cost = np.maximum(max_cost, tot_cost)

        # ---------- 5) 收盘估值 ----------
        last_close = np.where(has, c, last_close)
        mv = float(np.nansum(tot_sh * last_close))
        equity = cash + mv
        if N:
            weights = np.divide(tot_sh * last_close, equity, out=np.zeros(N), where=equity > 0)
            max_w = float(np.nanmax(weights)) if np.isfinite(weights).any() else 0.0
        else:
            max_w = 0.0
        daily_rows.append((d64, equity, cash, mv, mv / equity if equity > 0 else 0.0,
                           int((tot_sh > 0).sum()), int((shares > 0).sum()), max_w))

    # ---------- 汇总 ----------
    daily = pd.DataFrame(daily_rows, columns=["date", "equity", "cash", "market_value", "exposure",
                                              "n_holdings", "n_slots", "max_weight"]).set_index("date")
    daily.index = cal_index
    daily["return_pct"] = (daily["equity"] / initial_capital - 1) * 100
    values = daily["equity"].tolist()
    mdd = portfolio_curve.max_drawdown_pct(values)
    trough_idx = int(np.argmin(daily["equity"].to_numpy()))
    trough_date = cal_index[trough_idx].date()
    gran = portfolio_curve.resolve_granularity(len(daily), curve_granularity)
    day_dates = cal_index.date
    exit_dates = {pd.Timestamp(e["exit_date"]) for e in exits}
    sampled = portfolio_curve.sample_dates(list(day_dates), gran, keep=exit_dates | {trough_date})
    val_of = {d: v for d, v in zip(day_dates, values)}
    curve = [
        {"date": d.isoformat(), "portfolio_value": round(float(val_of[d]), 2),
         "portfolio_return_pct": round((val_of[d] / initial_capital - 1) * 100, 2)}
        for d in sampled
    ]

    # 个股明细
    end_mv = np.nansum(shares * np.nan_to_num(last_close)[:, None], axis=1) if N else np.zeros(0)
    details: list[dict] = []
    tot_unreal = 0.0
    held_end = tot_sh > 0
    for n in range(N):
        held_sh = int(tot_sh[n])
        cost_open = float(tot_cost[n])
        mv_end = float(end_mv[n]) if held_sh else 0.0
        unreal = mv_end - cost_open if held_sh else 0.0
        tot_unreal += unreal
        total_pnl = float(realized[n]) + unreal
        peak_cost = float(max_cost[n])
        traded = bool(n_buys[n] > 0 or n_exits[n] > 0)
        if not traded:
            status = "no_data" if not started[n] and not np.isfinite(last_close[n]) else "untriggered"
        else:
            status = "completed"
        details.append({
            "stock_code": codes[n], "stock_name": name_arr[n], "status": status,
            "composite_score": float(scores_arr[n]),
            "first_buy_date": iso[first_buy_t[n]] if first_buy_t[n] >= 0 else None,
            "last_buy_date": iso[last_buy_t[n]] if last_buy_t[n] >= 0 else None,
            "buy_price": (round(cost_open / held_sh, 4) if held_sh else
                          (round(float(last_avg_cost[n]), 4) if last_exit_date[n] else
                           (round(float(first_buy_px[n]), 4) if first_buy_t[n] >= 0 else None))),
            "exit_trade_date": last_exit_date[n],
            "exit_price": round(float(last_exit_px[n]), 4) if last_exit_date[n] else None,
            "return_pct": round(total_pnl / peak_cost * 100, 2) if peak_cost > 0 else 0.0,
            "allocated_capital": round(peak_cost, 2),                # 该股历史最大占用成本
            "final_capital": round(peak_cost + total_pnl, 2),        # 资金占用 + 已实现 + 浮动（与 return_pct 同口径）
            "realized_pnl": round(float(realized[n]), 2),
            "unrealized_pnl": round(unreal, 2),
            "total_pnl": round(total_pnl, 2),
            "end_shares": held_sh, "end_cost": round(cost_open, 2), "end_market_value": round(mv_end, 2),
            "avg_cost": round(cost_open / held_sh, 4) if held_sh else None,
            "end_close": round(float(last_close[n]), 4) if np.isfinite(last_close[n]) else None,
            "max_levels": int(max_slots[n]), "n_buys": int(n_buys[n]), "n_exits": int(n_exits[n]),
            "signal": "网格" if traded else "—", "error": None,
        })
    traded_details = [d for d in details if d["status"] == "completed" and d["allocated_capital"] > 0]
    win_rate = (round(100.0 * sum(1 for d in traded_details if d["total_pnl"] > 0) / len(traded_details), 1)
                if traded_details else None)
    best = max(traded_details, key=lambda d: d["return_pct"]) if traded_details else None
    worst = min(traded_details, key=lambda d: d["return_pct"]) if traded_details else None
    final_equity = float(values[-1])
    years = max((cal_index[-1] - cal_index[0]).days, 1) / 365.25
    buy_amount = sum(t["amount"] for t in trades if t["side"] == "buy")
    sell_amount = sum(t["amount"] for t in trades if t["side"] == "sell")
    metrics = {
        "initial_capital": float(initial_capital),
        "final_capital": round(final_equity, 2),
        "final_return_pct": round((final_equity / initial_capital - 1) * 100, 2),
        "max_drawdown_pct": mdd,
        "trough_date": trough_date.isoformat(),
        "positions_n": len(traded_details),
        "win_rate_pct": win_rate,
        "best_position": {"stock_code": best["stock_code"], "stock_name": best["stock_name"], "return_pct": best["return_pct"]} if best else None,
        "worst_position": {"stock_code": worst["stock_code"], "stock_name": worst["stock_name"], "return_pct": worst["return_pct"]} if worst else None,
        "cash_pct": round(float(daily["cash"].iloc[-1]) / final_equity * 100, 2) if final_equity > 0 else 0.0,
        "avg_exposure_pct": round(float(daily["exposure"].mean()) * 100, 2),
        "max_exposure_pct": round(float(daily["exposure"].max()) * 100, 2),
        "avg_holdings": round(float(daily["n_holdings"].mean()), 1),
        "n_buy_trades": len([t for t in trades if t["side"] == "buy"]),
        "n_exits": len(exits),
        "fees_total": round(float(fees_total), 2),
        "realized_pnl": round(float(realized.sum()), 2),
        "unrealized_pnl": round(tot_unreal, 2),
        "stocks_full_stack": int((max_slots >= K).sum()),
        "max_single_weight_pct": round(float(daily["max_weight"].max()) * 100, 2),
        "max_single_cost_pct": round(float(max_cost.max()) / initial_capital * 100, 2) if N else 0.0,
        "min_cash_pct": round(float(daily["cash"].min()) / initial_capital * 100, 2),
        "exits_win_rate_pct": (round(100.0 * sum(1 for e in exits if e["pnl"] > 0) / len(exits), 1) if exits else None),
        "avg_exit_hold_days": (round(float(np.mean([e["hold_days"] for e in exits])), 1) if exits else None),
        "turnover_ann": round((buy_amount + sell_amount) / 2 / float(daily["equity"].mean()) / years, 2) if years > 0 else None,
        "unit": round(float(unit), 2),
        "target_amounts": [round(float(x), 2) for x in target_amt],
        "error": None,
    }
    return {
        "strategy": STRATEGY_NAME,
        "params": asdict(p),
        "dates": [d.isoformat() for d in day_dates],
        "daily": [
            {"date": day_dates[i].isoformat(), "equity": round(float(equity), 2), "cash": round(float(cash_), 2),
             "market_value": round(float(mv_), 2), "exposure": round(float(expo), 4),
             "n_holdings": int(nh), "n_slots": int(ns)}
            for i, (equity, cash_, mv_, expo, nh, ns) in enumerate(
                zip(values, daily["cash"].tolist(), daily["market_value"].tolist(),
                    daily["exposure"].tolist(), daily["n_holdings"].tolist(), daily["n_slots"].tolist()))
        ],
        "curve": curve,
        "curve_granularity": gran,
        "curve_points_total": len(daily),
        "trades": trades,
        "exits": exits,
        "details": details,
        "metrics": metrics,
        "cancelled": False,
    }
