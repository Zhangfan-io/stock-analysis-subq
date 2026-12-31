# -*- coding: utf-8 -*-
"""K 线（日/周 K，前复权 OHLCV）：周聚合、区间裁剪、A/H 行情源、错误分支、HTTP 与前端契约。全部离线。"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from app.services.kline import KlineService, bars_to_json, slice_bars, to_weekly

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 31)


def _df(rows):
    """rows: [(date, open, high, low, close, volume)]"""
    return pd.DataFrame({
        "日期": pd.to_datetime([r[0] for r in rows]),
        "开盘": [r[1] for r in rows], "最高": [r[2] for r in rows], "最低": [r[3] for r in rows],
        "收盘": [r[4] for r in rows], "成交量": [r[5] for r in rows],
    })


ROWS = [
    # 旧的一周（只在 6m/all 区间，不在 3m）
    ("2026-07-15", 5.0, 5.2, 4.9, 5.1, 100.0),
    # 第 1 周（12-07 ~ 12-09）
    ("2026-12-07", 10.0, 10.5, 9.8, 10.2, 100.0),
    ("2026-12-08", 10.2, 11.0, 10.0, 10.8, 200.0),
    ("2026-12-09", 10.8, 10.9, 9.4, 9.6, 300.0),
    # 第 2 周（12-14 ~ 12-15）
    ("2026-12-14", 10.0, 12.0, 9.9, 11.5, 150.0),
    ("2026-12-15", 11.5, 13.0, 11.0, 12.5, 250.0),
    # 第 3 周（12-21 ~ 12-25）
    ("2026-12-21", 12.0, 12.2, 10.5, 10.8, 120.0),
    ("2026-12-25", 10.8, 11.0, 10.0, 10.4, 180.0),
]


class FakeMarket:
    def __init__(self, data, hk=None):
        self.data = data
        self.hk = hk or {}
        self.calls: list[tuple] = []

    def fetch_history_with_source(self, code, start, end):
        self.calls.append(("A", code, start, end))
        if code not in self.data:
            raise RuntimeError("模拟行情失败")
        d = self.data[code]
        d = d[(d["日期"].dt.date >= start) & (d["日期"].dt.date <= end)]
        return d.reset_index(drop=True), "测试前复权"

    def fetch_hk_history_with_source(self, code, start, end):
        self.calls.append(("HK", code, start, end))
        if code not in self.hk:
            raise RuntimeError("模拟港股失败")
        d = self.hk[code]
        d = d[(d["日期"].dt.date >= start) & (d["日期"].dt.date <= end)]
        return d.reset_index(drop=True), "测试港股前复权"


# ── 纯函数 ──────────────────────────────────────────────────────────────────────

def test_to_weekly_ohlcv_aggregation():
    w = to_weekly(_df(ROWS))
    assert len(w) == 4                                   # 07-15 那周 + 12 月的 3 周
    dec = w[w["日期"].dt.date >= date(2026, 12, 1)].reset_index(drop=True)
    # 第 1 周：开=首日开 10.0，高=11.0，低=9.4，收=末日收 9.6，量=100+200+300，日期=该周最后交易日 12-09
    r0 = dec.iloc[0]
    assert r0["日期"].date() == date(2026, 12, 9)
    assert (r0["开盘"], r0["最高"], r0["最低"], r0["收盘"], r0["成交量"]) == (10.0, 11.0, 9.4, 9.6, 600.0)
    assert dec.iloc[1]["日期"].date() == date(2026, 12, 15) and dec.iloc[1]["最高"] == 13.0 and dec.iloc[1]["收盘"] == 12.5
    assert dec.iloc[1]["成交量"] == 400.0
    assert dec.iloc[2]["日期"].date() == date(2026, 12, 25) and dec.iloc[2]["开盘"] == 12.0 and dec.iloc[2]["收盘"] == 10.4
    assert dec.iloc[2]["成交量"] == 300.0
    # 空表不报错
    assert to_weekly(pd.DataFrame()).empty


def test_slice_bars_ranges_and_bars_to_json():
    d = _df(ROWS)
    # 3m：今天 12-31 回看 92 天 → 9-30 起 → 07-15 被裁掉，剩 7 根日线
    s3 = slice_bars(d, range_key="3m", today=TODAY, period="day")
    assert len(s3) == 7 and s3["日期"].min().date() == date(2026, 12, 7)
    # 6m：回看 183 天 → 7-1 起 → 包含 07-15（8 根）
    assert len(slice_bars(d, range_key="6m", today=TODAY, period="day")) == 8
    # 周 K：3m 只剩 12 月 3 周；6m 含 7 月那周（4 周）
    assert len(slice_bars(d, range_key="3m", today=TODAY, period="week")) == 3
    assert len(slice_bars(d, range_key="6m", today=TODAY, period="week")) == 4
    # all：截止日之后的行不返回（服务层先按 today 过滤；slice 本身按 range）
    bars = bars_to_json(s3)
    assert bars[0] == {"date": "2026-12-07", "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2, "volume": 100.0}
    # 成交量缺失 → None 而不是 0
    d2 = _df([("2026-12-30", 1.0, 1.0, 1.0, 1.0, float("nan"))])
    assert bars_to_json(d2)[0]["volume"] is None


# ── KlineService ────────────────────────────────────────────────────────────────

def test_kline_service_a_share_ranges_periods_and_errors():
    market = FakeMarket({"600519": _df(ROWS)})
    svc = KlineService(market)
    res = svc.fetch("sh600519", range_key="3m", period="day", today=TODAY)
    assert res["code"] == "600519" and res["currency"] == "CNY" and res["adjust"] == "qfq"
    assert res["period"] == "day" and res["range"] == "3m" and res["count"] == 7
    assert res["from"] == "2026-12-07" and res["to"] == "2026-12-25" and res["source"] == "测试前复权"
    assert [b["date"] for b in res["bars"]][-1] == "2026-12-25"
    wk = svc.fetch("600519", range_key="6m", period="week", today=TODAY)
    assert wk["period"] == "week" and wk["count"] == 4
    assert wk["bars"][-1]["date"] == "2026-12-25" and wk["bars"][-1]["close"] == 10.4
    # 请求区间参数：daily 3m 从 today-99 起；weekly 6m 从 today-204 起
    assert market.calls[0][2] == TODAY - timedelta(days=99)
    assert market.calls[1][2] == TODAY - timedelta(days=204)
    # 错误分支
    with pytest.raises(ValueError, match="range"):
        svc.fetch("600519", range_key="2y", today=TODAY)
    with pytest.raises(ValueError, match="period"):
        svc.fetch("600519", period="min", today=TODAY)
    with pytest.raises(ValueError, match="行情拉取失败"):
        svc.fetch("000001", today=TODAY)
    with pytest.raises(ValueError, match="暂无行情"):
        KlineService(market).fetch("600519", range_key="3m", today=date(2027, 6, 1))
    with pytest.raises(ValueError, match="未配置行情服务"):
        KlineService(None).fetch("600519", today=TODAY)


def test_kline_service_hk_and_empty():
    hk = {"02601": _df([("2026-12-28", 26.5, 26.8, 26.4, 26.52, 7789734.0), ("2026-12-29", 26.7, 27.24, 26.46, 27.04, 10054371.0)])}
    market = FakeMarket({}, hk=hk)
    svc = KlineService(market)
    res = svc.fetch("hk02601", range_key="3m", period="day", today=TODAY)
    assert res["code"] == "02601.HK" and res["currency"] == "HKD" and res["source"] == "测试港股前复权"
    assert market.calls[0][0] == "HK" and market.calls[0][1] == "02601"
    assert res["count"] == 2 and res["bars"][-1]["close"] == 27.04
    # 空行情 → 暂无行情
    with pytest.raises(ValueError, match="暂无行情"):
        KlineService(FakeMarket({}, hk={"02601": _df([])})).fetch("02601.HK", today=TODAY)


# ── HTTP / 前端契约 ──────────────────────────────────────────────────────────────

def _reload_app_modules() -> None:
    for key in list(sys.modules):
        if key != "app" and key.startswith("app."):
            sys.modules.pop(key, None)


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_url = "sqlite:///" + str((tmp_path / "kline_http.db").resolve()).replace("\\", "/")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SKIP_AI_API", "1")
    monkeypatch.chdir(PROJECT_ROOT)
    _reload_app_modules()
    from app.config import get_settings

    get_settings.cache_clear()
    from fastapi.testclient import TestClient

    from app.main import analysis_service, app, kline_service

    monkeypatch.setattr(analysis_service, "_maintenance_loop", lambda: None)
    monkeypatch.setattr(kline_service, "market", FakeMarket({"600519": _df(ROWS)}, hk={"02601": _df([
        ("2026-12-28", 26.5, 26.8, 26.4, 26.52, 7789734.0), ("2026-12-29", 26.7, 27.24, 26.46, 27.04, 10054371.0)])}))
    with TestClient(app) as c:
        yield c
    from app.config import get_settings as live_settings

    live_settings.cache_clear()


def test_http_kline_and_ui_contract(client):
    home = client.get("/")
    assert home.status_code == 200
    html = home.text
    for token in ['id="kline-drawer"', 'id="kline-canvas"', 'id="kline-period"', 'id="kline-range"',
                  'id="kline-info"', 'id="kline-legend"', 'data-kperiod="day"', 'data-kperiod="week"',
                  'data-krange="3m"', 'data-krange="6m"', 'data-krange="1y"', 'data-krange="3y"', 'data-krange="all"',
                  'id="kline-close-btn"', "不画均线"]:
        assert token in html, token
    js = (PROJECT_ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for token in ["function openKline", "function closeKline", "function loadKline", "function paintKline",
                  "function onKlineMouseMove", "function klineOverlays", "GET(`/kline?code=",
                  'data-hd-act="kline"', "KLINE_UP", "成本线", "持有期最高", "data-close-kline", "kline-canvas"]:
        assert token in js, token
    # 图上不引入均线/RSI 等指标计算
    for gone in ["MA5", "MA20", "MA60", "RSI", "MACD"]:
        assert gone not in js.split("function paintKline")[1].split("function onKlineMouseMove")[0], gone

    r = client.get("/api/kline", params={"code": "600519", "range": "3m", "period": "day"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["code"] == "600519" and body["currency"] == "CNY" and body["count"] == 7
    assert body["bars"][0]["date"] == "2026-12-07" and body["bars"][0]["open"] == 10.0
    r = client.get("/api/kline", params={"code": "600519", "range": "6m", "period": "week"})
    assert r.status_code == 200 and r.json()["count"] == 4
    r = client.get("/api/kline", params={"code": "hk02601", "range": "3m", "period": "day"})
    assert r.status_code == 200
    hb = r.json()
    assert hb["code"] == "02601.HK" and hb["currency"] == "HKD" and hb["count"] == 2
    # 错误分支 → 400
    r = client.get("/api/kline", params={"code": "600519", "range": "2y"})
    assert r.status_code == 400 and "range" in r.json()["detail"]
    r = client.get("/api/kline", params={"code": "600519", "period": "min"})
    assert r.status_code == 400 and "period" in r.json()["detail"]
    r = client.get("/api/kline", params={"code": "000001"})
    assert r.status_code == 400 and "行情拉取失败" in r.json()["detail"]
