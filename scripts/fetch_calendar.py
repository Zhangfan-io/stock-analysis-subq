# -*- coding: utf-8 -*-
"""刷新本地交易日历 data/trade_calendar.csv（新浪 tool_trade_date_hist_sina；只在手动刷新时联网，运行时只读文件）。

用法：.venv\\Scripts\\python.exe scripts\\fetch_calendar.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "trade_calendar.csv"


def main() -> None:
    import akshare as ak

    df = ak.tool_trade_date_hist_sina()
    col = df.columns[0]
    dates = pd.to_datetime(df[col], errors="coerce").dropna().dt.strftime("%Y-%m-%d")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"trade_date": sorted(set(dates))}).to_csv(OUT, index=False)
    print(f"已写入 {OUT}：{len(dates)} 个交易日（{dates.min()} ~ {dates.max()}）")


if __name__ == "__main__":
    main()
