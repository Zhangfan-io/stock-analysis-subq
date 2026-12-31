# -*- coding: utf-8 -*-
"""K 线（日 K / 周 K，前复权；只返回 OHLCV，不计算均线 / RSI 等指标）。

数据源与估值/持仓一致：A 股走 ``market_service.fetch_history_with_source``（新浪→腾讯→东财兜底），
港股走 ``market_service.fetch_hk_history_with_source``（新浪港股前复权）；复用其磁盘缓存。
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from app.services.codes import currency_of, hk_digits, is_hk_code, normalize_holding_code
from app.utils import calendar_today, standardize_zh_a_daily_df

# 区间（自然日回看；"all" = 全部历史）。周 K 会多取 14 天再按区间裁剪，避免首周缺数据。
RANGE_DAYS: dict[str, int | None] = {"3m": 92, "6m": 183, "1y": 366, "3y": 1096, "all": None}
PERIODS = ("day", "week")
ALL_START = date(2000, 1, 1)


def _clean_daily(df: pd.DataFrame | None) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return pd.DataFrame()
    d = df.copy()
    if "收盘" not in d.columns:
        d = standardize_zh_a_daily_df(d)
    if d.empty or "日期" not in d.columns or "收盘" not in d.columns:
        return pd.DataFrame()
    d = d.copy()
    d["日期"] = pd.to_datetime(d["日期"], errors="coerce")
    for c in ("开盘", "最高", "最低", "收盘", "成交量"):
        if c not in d.columns:
            d[c] = pd.NA
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.dropna(subset=["日期", "收盘"]).sort_values("日期").drop_duplicates(subset=["日期"], keep="last")
    d = d.reset_index(drop=True)
    for c in ("开盘", "最高", "最低"):
        d[c] = d[c].fillna(d["收盘"])
    return d


def to_weekly(daily: pd.DataFrame) -> pd.DataFrame:
    """日线 → 周线（自然周 ISO 周分组；开=首日开、高=周内最高、低=周内最低、收=末日收、量=周合计、日期=该周最后交易日）。"""
    if daily is None or daily.empty:
        return pd.DataFrame(columns=["日期", "开盘", "最高", "最低", "收盘", "成交量"])
    iso = daily["日期"].dt.isocalendar()
    key = iso["year"].astype(int) * 100 + iso["week"].astype(int)
    g = daily.groupby(key, sort=True)
    has_vol = "成交量" in daily.columns and daily["成交量"].notna().any()
    out = pd.DataFrame({
        "日期": g["日期"].last(),
        "开盘": g["开盘"].first(),
        "最高": g["最高"].max(),
        "最低": g["最低"].min(),
        "收盘": g["收盘"].last(),
    })
    out["成交量"] = g["成交量"].sum(min_count=1) if has_vol else pd.NA
    return out.reset_index(drop=True).sort_values("日期").reset_index(drop=True)


def bars_to_json(df: pd.DataFrame) -> list[dict]:
    out: list[dict] = []
    for r in df.itertuples(index=False):
        vol = getattr(r, "成交量", None)
        out.append({
            "date": pd.Timestamp(r.日期).strftime("%Y-%m-%d"),
            "open": round(float(r.开盘), 4),
            "high": round(float(r.最高), 4),
            "low": round(float(r.最低), 4),
            "close": round(float(r.收盘), 4),
            "volume": None if pd.isna(vol) else round(float(vol), 2),
        })
    return out


def slice_bars(df: pd.DataFrame, *, range_key: str, today: date, period: str = "day") -> pd.DataFrame:
    """按区间裁剪（周 K 先聚合再按区间起点裁；避免首周只含半周）。"""
    if df.empty:
        return df
    days = RANGE_DAYS[range_key]
    out = to_weekly(df) if period == "week" else df
    if days is not None:
        cutoff = today - timedelta(days=days)
        out = out[out["日期"].dt.date >= cutoff]
    return out.reset_index(drop=True)


class KlineService:
    """``fetch(code, range_key, period, today)`` → OHLCV bars（前复权）+ 元信息；不画指标、不落库。"""

    def __init__(self, market=None):
        self.market = market

    def _load(self, code: str, start: date, end: date) -> tuple[pd.DataFrame, str]:
        if self.market is None:
            raise ValueError("未配置行情服务")
        if is_hk_code(code):
            fn = getattr(self.market, "fetch_hk_history_with_source", None)
            if fn is None:
                raise ValueError("行情服务不支持港股")
            return fn(hk_digits(code), start, end)
        return self.market.fetch_history_with_source(code, start, end)

    def fetch(self, code: str, *, range_key: str = "1y", period: str = "day", today: date | None = None) -> dict:
        code = normalize_holding_code(code)
        range_key = (range_key or "1y").strip().lower()
        period = (period or "day").strip().lower()
        if range_key not in RANGE_DAYS:
            raise ValueError("range 只能是 3m / 6m / 1y / 3y / all")
        if period not in PERIODS:
            raise ValueError("period 只能是 day / week")
        today = today or calendar_today()
        days = RANGE_DAYS[range_key]
        if days is None:
            start = ALL_START
        else:
            start = today - timedelta(days=days + (21 if period == "week" else 7))
        try:
            raw, source = self._load(code, start, today)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"行情拉取失败：{type(exc).__name__}: {str(exc)[:100]}") from exc
        d = _clean_daily(raw)
        if not d.empty:
            d = d[d["日期"].dt.date <= today].reset_index(drop=True)
        if d.empty:
            raise ValueError("暂无行情：该代码没有可用日线（检查代码或稍后重试）")
        d = slice_bars(d, range_key=range_key, today=today, period=period)
        if d.empty:
            raise ValueError("暂无行情：所选区间内没有日线")
        bars = bars_to_json(d)
        return {
            "code": code, "currency": currency_of(code), "adjust": "qfq", "source": source,
            "period": period, "range": range_key, "count": len(bars),
            "from": bars[0]["date"], "to": bars[-1]["date"], "bars": bars,
        }
