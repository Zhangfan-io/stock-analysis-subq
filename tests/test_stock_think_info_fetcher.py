"""StockThinkInfoFetcher：集成测试默认 mock AkShare，不依赖外网。"""
from __future__ import annotations

import contextlib
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


def test_collect_raw_and_processed_integration_mocked(monkeypatch):
    """全链路 mock：个股信息 + 日线 + 可选财务/估值/筹码，断言送模段落与 price_summary。"""
    import app.services.stock_think_info_fetcher as mod
    from app.services.stock_think_info_fetcher import StockThinkInfoFetcher, _resolve_top10_shareholder_date

    monkeypatch.setattr(StockThinkInfoFetcher, "_backoff", lambda self, attempt, quick=False: None)
    monkeypatch.setattr(mod, "_no_proxy", contextlib.nullcontext)
    monkeypatch.setattr(mod.time, "sleep", lambda *a, **k: None)

    top10_kwargs: dict = {}

    def _capture_top10(**kwargs):
        top10_kwargs.update(kwargs)
        return pd.DataFrame()

    info_df = pd.DataFrame(
        [
            {"item": "总市值", "value": 1e12},
            {"item": "行业", "value": "银行"},
        ]
    )
    dates = pd.bdate_range(end=pd.Timestamp(2026, 4, 28), periods=200)
    value_em_df = pd.DataFrame(
        {
            "数据日期": dates,
            "当日收盘价": np.linspace(10.0, 20.0, 200),
            "当日涨跌幅": 0.0,
            "总市值": 1e11,
            "流通市值": 9e10,
            "PE(TTM)": 20.0,
            "PE(静)": 18.0,
            "市净率": 1.5,
            "市销率": 0.5,
        }
    )

    monkeypatch.setattr(mod.ak, "stock_individual_info_em", lambda **kw: info_df)
    monkeypatch.setattr(mod.ak, "stock_financial_analysis_indicator", lambda **kw: pd.DataFrame())
    monkeypatch.setattr(mod.ak, "stock_value_em", lambda **kw: value_em_df.copy())
    monkeypatch.setattr(mod.ak, "stock_gdfx_top_10_em", _capture_top10)
    chip = pd.DataFrame(
        [
            {
                "日期": pd.Timestamp(2026, 4, 28),
                "获利比例": 0.5,
                "平均成本": 15.0,
                "90成本-低": 14.0,
                "90成本-高": 16.0,
                "90集中度": 0.1,
                "70成本-低": 14.5,
                "70成本-高": 15.5,
                "70集中度": 0.08,
            }
        ]
    )
    monkeypatch.setattr(mod.ak, "stock_cyq_em", lambda **kw: chip)

    proc, raw, sidecar = StockThinkInfoFetcher().collect_raw_and_processed_text(
        "000001",
        "平安银行",
        datetime(2026, 4, 28, 12, 0, 0),
    )

    assert isinstance(sidecar, dict) and "daily" in sidecar and "basic_info" in sidecar
    assert "# 个股信息" in proc
    assert "# 行情结构化摘要" in proc
    assert "# 估值关键指标" in proc
    assert "# 个股信息" in raw
    assert len(raw) > 50
    assert '"snapshot"' in proc
    assert '"windows"' in proc
    assert '"samples"' in proc
    assert '"last_price": null' not in proc.split("# 行情结构化摘要", 1)[-1][:2000]
    assert top10_kwargs.get("date") == _resolve_top10_shareholder_date()


def test_write_market_io_under_project_data_market_io(tmp_path, monkeypatch):
    from datetime import datetime

    from app.services import report_export as re

    monkeypatch.setattr(re, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(re, "utcnow", lambda: datetime(2026, 5, 8, 12, 0, 0))

    paths = re.write_market_io_files(7, "002594", "比亚迪", "RAW_LINE", "PROC_LINE")
    raw_p = Path(paths["raw"])
    pro_p = Path(paths["processed"])
    assert raw_p.parent.name == "info"
    assert raw_p.parent == pro_p.parent
    assert raw_p.parent.parent.name == "2026-05-08"
    assert raw_p.parent.parent.parent.name == "data"
    assert "002594" in raw_p.name and "比亚迪" in raw_p.name and "rid7" in raw_p.name
    assert raw_p.name.endswith("_处理前行情.txt")
    assert pro_p.name.endswith("_处理后行情.txt")
    assert raw_p.read_text(encoding="utf-8") == "RAW_LINE"
    assert pro_p.read_text(encoding="utf-8") == "PROC_LINE"

    ai_path = Path(re.write_analysis_result_txt(7, "002594", "比亚迪", 88, "AI_FULL"))
    assert ai_path.parent == raw_p.parent
    assert "002594" in ai_path.name and "比亚迪" in ai_path.name and "rid7" in ai_path.name
    assert ai_path.name.endswith("_AI分析.txt")
    assert ai_path.read_text(encoding="utf-8") == "AI_FULL"


def test_write_market_io_empty_name_uses_placeholder(tmp_path, monkeypatch):
    from datetime import datetime

    from app.services import report_export as re

    monkeypatch.setattr(re, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(re, "utcnow", lambda: datetime(2026, 5, 8, 12, 0, 0))
    paths = re.write_market_io_files(1, "600000", "", "R", "P")
    assert "未命名" in Path(paths["raw"]).name
