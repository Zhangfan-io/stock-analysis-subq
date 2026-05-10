"""StockThinkInfoFetcher 离线单测：规范化列名、缓存日线、成交量全 0 回退。"""
from __future__ import annotations

import contextlib
import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import re

from app.services.stock_think_info_fetcher import (  # noqa: E402
    StockThinkInfoFetcher,
    _normalize_a_share_code,
    _resolve_top10_shareholder_date,
)
from app.utils import (  # noqa: E402
    akshare_stock_individual_info_em_df_to_dict,
    standardize_zh_a_daily_df,
)


def test_normalize_zfill_and_strip_prefix():
    assert _normalize_a_share_code("sz000001") == "000001"
    assert _normalize_a_share_code("SH600036") == "600036"
    assert _normalize_a_share_code("2594") == "002594"


def test_normalize_invalid():
    with pytest.raises(ValueError):
        _normalize_a_share_code("xxx")


def test_df_to_individual_info_chinese_columns():
    df = pd.DataFrame({"项目": ["总市值", "流通市值"], "值": [100, 50]})
    d = akshare_stock_individual_info_em_df_to_dict(df)
    assert d["总市值"] == 100
    assert d["流通市值"] == 50


def test_standardize_daily_english_columns():
    df = pd.DataFrame(
        {
            "date": pd.date_range("2026-01-01", periods=5),
            "open": [1.0] * 5,
            "close": [10, 11, 12, 13, 14],
            "high": [2.0] * 5,
            "low": [0.5] * 5,
            "volume": [1000.0] * 5,
        }
    )
    out = standardize_zh_a_daily_df(df)
    assert list(out.columns) == ["日期", "开盘", "收盘", "最高", "最低", "成交量"]
    assert len(out) == 5


def test_top10_shareholder_date_format():
    assert re.fullmatch(r"\d{8}", _resolve_top10_shareholder_date())


def test_standardize_daily_uses_close_alias():
    df = pd.DataFrame(
        {
            "数据日期": pd.date_range("2026-01-01", periods=5),
            "当日收盘价": [10.0, 11.0, 12.0, 13.0, 14.0],
            "成交量": [1000.0] * 5,
        }
    )
    out = standardize_zh_a_daily_df(df)
    assert not out["收盘"].isna().all()
    assert (out["开盘"] == out["收盘"]).all() and (out["最高"] == out["收盘"]).all()


def test_standardize_datetime_index():
    ix = pd.date_range("2026-01-01", periods=3)
    df = pd.DataFrame({"close": [1.0, 2.0, 3.0], "volume": [1.0, 1.0, 1.0]}, index=ix)
    out = standardize_zh_a_daily_df(df)
    assert not out.empty
    assert "日期" in out.columns


def test_format_symbol():
    f = StockThinkInfoFetcher()
    assert f.format_symbol("600036") == "sh600036"
    assert f.format_symbol("000001") == "sz000001"


def test_collect_with_cached_daily_all_volume_zero(monkeypatch):
    """成交量全为 0 时不应误删行；行情摘要须含有效 last_price 与 price_summary。"""
    import app.services.stock_think_info_fetcher as mod

    monkeypatch.setattr(StockThinkInfoFetcher, "_backoff", lambda self, attempt, quick=False: None)
    monkeypatch.setattr(mod, "_no_proxy", contextlib.nullcontext)
    monkeypatch.setattr(mod.time, "sleep", lambda *a, **k: None)

    dates = pd.date_range(end=datetime(2026, 4, 28), periods=200, freq="B")
    cached = pd.DataFrame(
        {
            "日期": dates,
            "开盘": np.linspace(10.0, 20.0, 200),
            "收盘": np.linspace(10.0, 20.0, 200),
            "最高": np.linspace(11.0, 21.0, 200),
            "最低": np.linspace(9.0, 19.0, 200),
            "成交量": np.zeros(200),
        }
    )

    monkeypatch.setattr(
        mod.ak,
        "stock_individual_info_em",
        lambda **kw: pd.DataFrame([{"item": "总市值", "value": 1e12}]),
    )
    monkeypatch.setattr(
        mod.ak,
        "stock_financial_analysis_indicator",
        lambda **kw: pd.DataFrame(),
    )
    monkeypatch.setattr(mod.ak, "stock_value_em", lambda **kw: pd.DataFrame())
    monkeypatch.setattr(mod.ak, "stock_gdfx_top_10_em", lambda **kw: pd.DataFrame())
    monkeypatch.setattr(mod.ak, "stock_cyq_em", lambda **kw: pd.DataFrame())

    proc, _raw, sidecar = StockThinkInfoFetcher().collect_raw_and_processed_text(
        "000001",
        "测试银行",
        datetime(2026, 4, 28),
        cached_daily=cached,
    )

    assert isinstance(sidecar, dict) and "daily" in sidecar
    assert "# 个股信息" in proc
    assert '"总市值"' in proc or "总市值" in proc
    assert "# 行情结构化摘要" in proc
    tail = proc.split("# 行情结构化摘要", 1)[-1]
    assert '"last_price"' in tail
    block = tail[:8000]
    assert '"snapshot"' in block
    assert '"windows"' in block
    assert '"samples"' in block
