# -*- coding: utf-8 -*-
"""分红口径工具（纯函数，无网络）：分红送配事件加载、前复权→不复权还原、红利税、对账。

背景：新浪/东财「前复权」价格已经把现金分红从历史价里扣掉（等价于分红按除权日再投回同一只股票、税前）。
所以在 前复权 价格上再叠加「假设 3% 分红再投」会重复计算。正确做法二选一：
  1) 只用前复权（dividend_mode="qfq"）：收益里已含个股分红再投，不再叠加任何股息假设；
  2) 实际分红（dividend_mode="actual"）：用本模块把前复权还原成不复权价 + 除权除息日实际每股分红/送转，
     按「现金分红按当时市值占比再买入全部持仓」等规则模拟（红利税按持有期）。

事件表：data/dividends/dividend_events.csv（scripts/fetch_dividends.py 抓取），列：
  code, ex_date, cash_per_share(每股税前现金), bonus_per_share(每股送转合计), ...
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

DEFAULT_EVENTS_PATH = Path(__file__).resolve().parents[2] / "data" / "dividends" / "dividend_events.csv"


def events_path() -> Path:
    return Path(DEFAULT_EVENTS_PATH)


def load_events(path: str | Path | None = None, *, required: bool = False) -> pd.DataFrame:
    """读分红事件表 → DataFrame[code, ex_date, cash_per_share, bonus_per_share]；文件不存在且不强制要求时返回空表。"""
    p = Path(path) if path else DEFAULT_EVENTS_PATH
    if not p.exists():
        if required:
            raise FileNotFoundError(f"分红事件表不存在：{p}（先运行 scripts/fetch_dividends.py）")
        return pd.DataFrame({"code": pd.Series(dtype=str), "ex_date": pd.Series(dtype="datetime64[ns]"),
                             "cash_per_share": pd.Series(dtype=float), "bonus_per_share": pd.Series(dtype=float)})
    df = pd.read_csv(p, dtype={"code": str})
    df["code"] = df["code"].str.zfill(6)
    df["ex_date"] = pd.to_datetime(df["ex_date"]).dt.normalize()
    df["cash_per_share"] = pd.to_numeric(df.get("cash_per_share", 0), errors="coerce").fillna(0.0)
    df["bonus_per_share"] = pd.to_numeric(df.get("bonus_per_share", 0), errors="coerce").fillna(0.0)
    df = df[df["ex_date"].notna()]
    return df[["code", "ex_date", "cash_per_share", "bonus_per_share"]].reset_index(drop=True)


def events_by_code(events: pd.DataFrame | None, codes: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """按股票分组；codes 给了就只返回这些（没事件的股票给空表）。"""
    out = {c: pd.DataFrame(columns=["ex_date", "cash_per_share", "bonus_per_share"]) for c in (codes or [])}
    if events is None or len(events) == 0:
        return out
    if codes is not None:
        events = events[events["code"].isin(codes)]
    for c, g in events.groupby("code"):
        out[str(c)] = g[["ex_date", "cash_per_share", "bonus_per_share"]].sort_values("ex_date").reset_index(drop=True)
    return out


def dividend_tax_rate(holding_days: float) -> float:
    """A 股个人红利税（卖出时按持股期补扣，先进先出）：≤1 个月 20%；1 个月~1 年 10%；超过 1 年免征。"""
    if holding_days <= 30:
        return 0.20
    if holding_days <= 365:
        return 0.10
    return 0.0


def reconstruct_raw(qfq: pd.Series, ev: pd.DataFrame | None, anchor: pd.Timestamp | str | None = None) -> pd.Series:
    """前复权收盘价 → 不复权收盘价（用分红送配事件反推）。

    qfq_t = raw_t × Π_{s: ex_date_s > t} k_s,  k_s = 1 / (1 + r_s + D_s × A_s / qfq_prev_s)
    （D_s 每股税前现金、r_s 每股送转、A_s = ex-date 之后所有事件 k 的乘积，从后往前递推）。

    ``anchor`` 是前复权序列的基准日（价格以该日实际价为准；新浪/东财前复权以最新交易日为基准）。
    缺省用 qfq 最后一个日期；若传入的 qfq 是截取过的片段（回测只取窗口），应显式传抓数当天/最新交易日作为 anchor，
    否则区间结束后的除权除息事件（已反映在前复权价里）不会被还原回来。
    """
    qfq = qfq.astype(float).dropna()
    if ev is None or len(ev) == 0 or len(qfq) == 0:
        return qfq.copy()
    anchor_ts = pd.Timestamp(anchor) if anchor is not None else qfq.index[-1]
    ev = ev[pd.to_datetime(ev["ex_date"]) <= anchor_ts]
    if len(ev) == 0:
        return qfq.copy()
    dates = qfq.index.values
    k = np.ones(len(qfq), dtype=float)
    A = 1.0
    for r in ev.sort_values("ex_date", ascending=False).itertuples(index=False):
        ex = np.datetime64(pd.Timestamp(r.ex_date).normalize())
        pos = int(np.searchsorted(dates, ex, side="left"))     # 第一个 >= 除权除息日的交易日
        if pos == 0:
            continue                                          # 除权在首日之前：不影响窗口内价格
        qfq_prev = float(qfq.iloc[pos - 1])
        D, b = float(r.cash_per_share), float(r.bonus_per_share)
        if qfq_prev <= 0 or (D <= 0 and b <= 0):
            continue
        k_s = 1.0 / (1.0 + b + D * A / qfq_prev)
        k[:pos] *= k_s
        A = k_s * A
    return pd.Series(qfq.values / k, index=qfq.index, name="raw")


def verify_reconstruction(qfq: pd.Series, raw: pd.Series, ev: pd.DataFrame | None, anchor=None) -> dict:
    """对账：不复权价 + 除权日现金分红按当日收盘再投同一只（税前、不计费）应复现前复权总收益。

    返回 dict(qfq_total, drip_total, diff_pp)；diff_pp 绝对值应接近 0（<0.05pp 说明还原与事件表一致）。
    """
    q = qfq.astype(float).dropna()
    r = raw.astype(float).dropna()
    if len(q) < 2:
        return {"qfq_total": None, "drip_total": None, "diff_pp": None}
    if ev is None or len(ev) == 0:
        return {"qfq_total": float(q.iloc[-1] / q.iloc[0] - 1), "drip_total": float(r.iloc[-1] / r.iloc[0] - 1), "diff_pp": 0.0}
    anchor_ts = pd.Timestamp(anchor) if anchor is not None else q.index[-1]
    e = ev[(pd.to_datetime(ev["ex_date"]) > q.index[0]) & (pd.to_datetime(ev["ex_date"]) <= min(anchor_ts, q.index[-1]))]
    dates = q.index.values
    by_pos: dict[int, list] = {}
    for row in e.itertuples(index=False):
        ex = np.datetime64(pd.Timestamp(row.ex_date).normalize())
        pos = int(np.searchsorted(dates, ex, side="left"))
        if 0 < pos < len(q):
            by_pos.setdefault(pos, []).append((float(row.cash_per_share), float(row.bonus_per_share)))
    shares = 1.0 / float(r.iloc[0])                     # 1 元初始
    for i in range(1, len(q)):
        for D, b in by_pos.get(i, []):
            cash = shares * D
            shares *= (1.0 + b)
            shares += cash / float(r.iloc[i])           # 税前、按除权日收盘价再投同一只
    drip_total = shares * float(r.iloc[-1]) - 1.0
    qfq_total = float(q.iloc[-1] / q.iloc[0] - 1.0)
    return {"qfq_total": qfq_total, "drip_total": float(drip_total), "diff_pp": abs(drip_total - qfq_total) * 100.0}
