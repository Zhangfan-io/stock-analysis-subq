# -*- coding: utf-8 -*-
"""抓 A 股历史分红送配（东财，按报告期批量）→ data/dividends/dividend_events.csv

字段：code, ex_date(除权除息日), cash_per_share(每股税前现金分红), bonus_per_share(每股送转合计),
      report_period, ann_date(预案公告日), dividend_yield_pct(方案股息率%)。
用法：.venv\\Scripts\\python.exe scripts\\fetch_dividends.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import akshare as ak
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "dividends"
OUT_DIR.mkdir(parents=True, exist_ok=True)
EVENTS = OUT_DIR / "dividend_events.csv"
RAW = OUT_DIR / "fhps_by_period.csv"


def _col(cols, *keys, exclude=()):
    for c in cols:
        if all(k in c for k in keys) and not any(x in c for x in exclude):
            return c
    return None


def normalize(df: pd.DataFrame, period: str) -> pd.DataFrame:
    cols = list(df.columns)
    c_code = _col(cols, "代码")
    c_cash = _col(cols, "现金分红", "比例")
    c_bonus = _col(cols, "送转", "总比例")
    c_ex = _col(cols, "除权除息")
    c_ann = _col(cols, "预案公告") or _col(cols, "最新公告")
    c_prog = _col(cols, "方案进度")
    c_yld = _col(cols, "股息率")
    out = pd.DataFrame({
        "code": df[c_code].astype(str).str.zfill(6),
        "cash_per10": pd.to_numeric(df[c_cash], errors="coerce") if c_cash else 0.0,
        "bonus_per10": pd.to_numeric(df[c_bonus], errors="coerce") if c_bonus else 0.0,
        "ex_date": pd.to_datetime(df[c_ex], errors="coerce") if c_ex else pd.NaT,
        "ann_date": pd.to_datetime(df[c_ann], errors="coerce") if c_ann else pd.NaT,
        "progress": df[c_prog].astype(str) if c_prog else "",
        "yield_pct": pd.to_numeric(df[c_yld], errors="coerce") if c_yld else pd.NA,
    })
    out["report_period"] = period
    out["name"] = df[_col(cols, "名称")] if _col(cols, "名称") else ""
    return out


def main():
    periods = []
    for y in range(2009, 2027):
        for md in ("0630", "1231"):
            p = f"{y}{md}"
            if p <= "20260630":
                periods.append(p)
    frames, fails = [], []
    t0 = time.time()
    for p in periods:
        try:
            d = ak.stock_fhps_em(date=p)
            if d is not None and len(d):
                frames.append(normalize(d, p))
            print(p, "rows", 0 if d is None else len(d), f"{time.time()-t0:.0f}s", flush=True)
        except Exception as e:  # 某些早期报告期可能没有数据
            fails.append(p)
            print(p, "ERR", type(e).__name__, str(e)[:100], flush=True)
        time.sleep(0.3)
    raw = pd.concat(frames, ignore_index=True)
    raw.to_csv(RAW, index=False, encoding="utf-8-sig")
    ev = raw[raw["progress"].str.contains("实施", na=False) & raw["ex_date"].notna()].copy()
    ev["cash_per_share"] = (ev["cash_per10"].fillna(0) / 10.0).round(6)
    ev["bonus_per_share"] = (ev["bonus_per10"].fillna(0) / 10.0).round(6)
    ev = ev[(ev["cash_per_share"] > 0) | (ev["bonus_per_share"] > 0)]
    ev = ev.sort_values(["code", "ex_date", "report_period"]).drop_duplicates(["code", "ex_date"], keep="last")
    cols = ["code", "name", "ex_date", "cash_per_share", "bonus_per_share", "report_period", "ann_date", "yield_pct"]
    ev[cols].to_csv(EVENTS, index=False, encoding="utf-8-sig")
    print("periods", len(periods), "failed", fails)
    print("events", len(ev), "stocks", ev["code"].nunique(), "ex_date range", ev["ex_date"].min().date(), "->", ev["ex_date"].max().date())
    print("by year:\n", ev["ex_date"].dt.year.value_counts().sort_index().to_string())


if __name__ == "__main__":
    main()
