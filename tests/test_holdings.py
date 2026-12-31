# -*- coding: utf-8 -*-
"""我的持仓（持仓账本 + 估值 + 实时行情 + 港股汇率）：纯函数、服务层、HTTP 接口与前端契约。全部离线。"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Holding, HoldingTrade, PortfolioAccount, Stock
from app.services import holdings as hd
from app.services.holdings import HoldingsService
from app.services.valuation import ValuationService, compute_position, summarize_positions

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    Base.metadata.create_all(bind=engine)
    try:
        yield session
    finally:
        session.close()


def _bars(rows):
    """rows: [(date, close), ...] → 日线 DataFrame。"""
    return pd.DataFrame({
        "日期": pd.to_datetime([r[0] for r in rows]),
        "开盘": [r[1] for r in rows],
        "最高": [r[1] for r in rows],
        "最低": [r[1] for r in rows],
        "收盘": [r[1] for r in rows],
        "成交量": 1.0,
    })


class FakeMarket:
    def __init__(self, data: dict[str, pd.DataFrame], hk_data: dict[str, pd.DataFrame] | None = None):
        self.data = data
        self.hk_data = hk_data or {}
        self.calls: list[tuple[str, date, date]] = []
        self.hk_calls: list[tuple[str, date, date]] = []

    def fetch_history_with_source(self, code: str, start: date, end: date):
        self.calls.append((code, start, end))
        rows = self.data.get(code)
        if rows is None:
            raise RuntimeError("模拟行情失败")
        d = rows.copy()
        d = d[(d["日期"].dt.date >= start) & (d["日期"].dt.date <= end)]
        return d.reset_index(drop=True), "测试前复权"

    def fetch_hk_history_with_source(self, code: str, start: date, end: date):
        self.hk_calls.append((code, start, end))
        rows = self.hk_data.get(code)
        if rows is None:
            raise RuntimeError("模拟港股行情失败")
        d = rows.copy()
        d = d[(d["日期"].dt.date >= start) & (d["日期"].dt.date <= end)]
        return d.reset_index(drop=True), "测试港股前复权"


class FakeQuotes:
    def __init__(self, quotes: dict | None = None, fx: float | None = None):
        self.quotes = quotes or {}
        self.fx = fx
        self.calls: list[list[str]] = []

    def fetch(self, codes: list[str]):
        self.calls.append(list(codes))
        out = {"quotes": {c: self.quotes[c] for c in codes if c in self.quotes}, "fx": {}}
        if self.fx:
            out["fx"]["HKDCNY"] = self.fx
        return out


# ── 纯函数：估值口径 ────────────────────────────────────────────────────────────

def test_estimate_trade_fee_matches_a_share_rates():
    assert hd.estimate_trade_fee("buy", 10.0, 1000) == pytest.approx(5.10)
    assert hd.estimate_trade_fee("sell", 10.0, 1000) == pytest.approx(10.10)
    assert hd.estimate_trade_fee("buy", 100.0, 10000) == pytest.approx(260.0)
    assert hd.estimate_trade_fee("sell", 100.0, 10000) == pytest.approx(760.0)
    assert hd.estimate_trade_fee("buy", 0, 100) == 0.0


def _pos(rows, **kw):
    today = kw.pop("today", date(2024, 1, 31))
    base = dict(holding_id=1, code="600519", name="测试", shares=1000.0, cost_price=10.0,
                buy_date=date(2024, 1, 2), note=None,
                bars=rows if isinstance(rows, pd.DataFrame) else _bars(rows), today=today)
    base.update(kw)
    return compute_position(**base)


def test_position_peak_drawdown_and_valuation():
    rows = [("2024-01-02", 10.0), ("2024-01-10", 12.0), ("2024-01-15", 10.2)]
    p = _pos(rows)
    assert p["price"] == 10.2 and p["prev_close"] == 12.0
    assert p["peak_price"] == 12.0 and p["peak_date"] == "2024-01-10"
    assert p["drawdown_pct"] == pytest.approx(-15.0)             # 10.2 / 12 - 1 = -15%（只展示）
    assert "triggered" not in p and "threshold_pct" not in p and "trailing_stop_pct" not in p
    assert p["market_value"] == pytest.approx(10200.0)
    assert p["pnl"] == pytest.approx(200.0) and p["pnl_pct"] == pytest.approx(2.0)
    assert p["today_pnl"] == pytest.approx(-1800.0)               # 1000 × (10.2 − 12)
    assert p["change_pct"] == pytest.approx(-15.0)
    assert p["holding_days"] == 29
    assert p["asset_class"] == "stock" and p["currency"] == "CNY"


def test_position_peak_only_counts_bars_since_buy_date_and_lookback():
    rows = [("2023-12-29", 20.0), ("2024-01-02", 10.0), ("2024-01-10", 12.0), ("2024-01-15", 10.2)]
    p = _pos(rows, buy_date=date(2024, 1, 10))
    assert p["peak_price"] == 12.0 and p["drawdown_pct"] == pytest.approx(-15.0)
    p2 = _pos(rows, buy_date=date(2024, 1, 15))
    assert p2["peak_price"] == 10.2 and p2["drawdown_pct"] == 0.0
    today = date(2025, 6, 30)
    old = [("2023-06-01", 30.0), ("2025-01-10", 12.0), ("2025-06-30", 10.5)]
    p3 = _pos(old, buy_date=None, today=today)
    assert p3["peak_price"] == 12.0   # 没填买入日：只看最近一年


def test_position_missing_or_empty_bars():
    p = _pos([], today=date(2024, 1, 31))
    assert p["price"] is None and p["market_value"] is None and p["quote_error"]
    p2 = _pos([("2023-01-02", 10.0)], buy_date=date(2024, 1, 2), today=date(2024, 1, 31))
    assert p2["price"] is None and p2["quote_error"]


def test_cost_optional_realtime_overlay_and_asset_class():
    today = date(2026, 12, 29)
    bars = _bars([("2026-12-01", 10.0), ("2026-12-15", 12.0), ("2026-12-28", 10.5)])
    p = _pos(bars, cost_price=None, today=today)
    assert p["cost_price"] is None and p["cost_amount"] is None and p["pnl"] is None and p["pnl_pct"] is None
    assert p["price"] == pytest.approx(10.5) and p["market_value"] == pytest.approx(10500.0)
    assert p["peak_price"] == pytest.approx(12.0) and p["drawdown_pct"] == pytest.approx(-12.5)
    # 实时行情覆盖现价与昨收，并把实时价算进最高价
    p2 = _pos(bars, today=today, realtime={"price": 13.0, "prev_close": 10.5, "quote_time": "2026/12/29 15:00:00"})
    assert p2["price"] == 13.0 and p2["realtime"] is True and p2["prev_close"] == 10.5
    assert p2["peak_price"] == 13.0 and p2["peak_date"] == today.isoformat() and p2["drawdown_pct"] == 0.0
    assert p2["today_pnl"] == pytest.approx(1000 * (13.0 - 10.5))
    p3 = _pos([], today=today, realtime={"price": 13.0, "prev_close": 10.5})
    assert p3["price"] == 13.0 and p3["peak_price"] == 13.0 and p3["quote_error"] is None
    p4 = _pos(bars, today=today, asset_class="bond")
    assert p4["asset_class"] == "bond"


def test_hk_cost_fx_rate_makes_cny_pnl_include_fx():
    # 港股：1000 股 @100 HKD，成本入账汇率 0.80 → 成本 ¥80,000；现价 110 HKD，今日汇率 0.85 → 市值 ¥93,500
    p = _pos([("2024-01-02", 100.0), ("2024-01-31", 110.0)], shares=1000.0, cost_price=100.0,
             code="02601.HK", currency="HKD", fx_rate=0.85, cost_fx_rate=0.80, today=date(2024, 1, 31))
    assert p["market_value"] == pytest.approx(110000.0) and p["market_value_cny"] == pytest.approx(93500.0)
    assert p["cost_amount_cny"] == pytest.approx(80000.0)
    assert p["pnl"] == pytest.approx(10000.0)                 # 本币（HKD）
    assert p["pnl_cny"] == pytest.approx(13500.0)             # ¥：含汇兑损益（10500 价差 + 3000 汇兑）
    assert p["pnl_pct"] == pytest.approx(10.0)                # 本币收益率
    assert p["fx_rate"] == 0.85 and p["cost_fx_rate"] == 0.8
    # 没记成本汇率（cost_fx_rate None）→ 退回今日汇率，pnl_cny = 本币 pnl × 今日汇率
    p2 = _pos([("2024-01-02", 100.0), ("2024-01-31", 110.0)], shares=1000.0, cost_price=100.0,
              code="02601.HK", currency="HKD", fx_rate=0.85, today=date(2024, 1, 31))
    assert p2["pnl_cny"] == pytest.approx(8500.0)


def test_summarize_positions_totals_weights_and_class_breakdown():
    items = [
        {"market_value": 6000.0, "cost_amount": 5000.0, "pnl": 1000.0, "today_pnl": 100.0, "asset_class": "stock"},
        {"market_value": 3000.0, "cost_amount": 3200.0, "pnl": -200.0, "today_pnl": -50.0, "asset_class": "bond"},
    ]
    sm = summarize_positions(items, cash=1000.0)
    assert sm["market_value"] == 9000.0 and sm["cash"] == 1000.0 and sm["total_assets"] == 10000.0
    assert sm["total_cost"] == 8200.0 and sm["total_pnl"] == 800.0
    assert sm["total_pnl_pct"] == pytest.approx(800 / 8200 * 100, abs=0.01)
    assert sm["today_pnl"] == 50.0
    assert sm["position_pct"] == pytest.approx(90.0)
    assert sm["by_class"] == {"stock": 6000.0, "bond": 3000.0}
    assert sm["count"] == 2 and "triggered_count" not in sm
    assert items[0]["weight_pct"] == pytest.approx(60.0) and items[1]["weight_pct"] == pytest.approx(30.0)


# ── 服务层：账本 ────────────────────────────────────────────────────────────────

def test_holding_crud_and_validation(db):
    db.add(Stock(code="600519", name="贵州茅台"))
    db.commit()
    svc = HoldingsService()
    acc = svc.get_account(db)
    assert acc.cash == 0.0

    h = svc.add_holding(db, code="sh600519", shares=100, cost_price=1500, buy_date=date(2025, 1, 2))
    assert h.code == "600519" and h.name == "贵州茅台" and h.asset_class == "stock" and h.fx_rate is None
    b = svc.add_holding(db, code="511010", name="国债ETF", shares=100, cost_price=100, asset_class="bond")
    assert b.asset_class == "bond"
    with pytest.raises(ValueError, match="已有"):
        svc.add_holding(db, code="600519", shares=100, cost_price=10)
    with pytest.raises(ValueError, match="持仓股数"):
        svc.add_holding(db, code="000001", name="平安银行", shares=0, cost_price=10)
    with pytest.raises(ValueError, match="asset_class"):
        svc.add_holding(db, code="000001", name="平安银行", shares=100, cost_price=10, asset_class="cash")

    upd = svc.update_holding(db, h.id, {"shares": 200, "asset_class": "bond", "note": "核心仓"})
    assert upd.shares == 200.0 and upd.asset_class == "bond" and upd.note == "核心仓"
    upd2 = svc.update_holding(db, h.id, {"cost_price": None})
    assert upd2.cost_price is None
    with pytest.raises(ValueError, match="不存在"):
        svc.update_holding(db, 9999, {"shares": 1})
    svc.delete_holding(db, h.id)
    assert len(svc.list_holdings(db)) == 1


def test_hk_holding_stores_cost_fx_rate(db):
    svc = HoldingsService(quote_provider=FakeQuotes(fx=0.85))
    h = svc.add_holding(db, code="hk02601", name="中国太保", shares=3000, cost_price=20.0)
    assert h.code == "02601.HK" and h.fx_rate == pytest.approx(0.85) and h.cost_price == 20.0
    h2 = svc.add_holding(db, code="02628.HK", name="中国人寿", shares=1000)   # 无成本 → 不记汇率
    assert h2.fx_rate is None
    # 改成本 → 按当天汇率记；清空成本 → 清空汇率
    h3 = svc.update_holding(db, h2.id, {"cost_price": 23.0})
    assert h3.fx_rate == pytest.approx(0.85)
    h4 = svc.update_holding(db, h2.id, {"cost_price": None})
    assert h4.fx_rate is None
    with pytest.raises(ValueError, match="持仓里已有"):
        svc.add_holding(db, code="02601.HK", shares=1)


def test_buy_sell_updates_cost_cash_and_realized_pnl(db):
    svc = HoldingsService()
    svc.update_account(db, cash=20000)
    t1 = svc.apply_trade(db, code="600519", name="贵州茅台", side="buy", price=10, shares=1000, trade_date=date(2025, 1, 2))
    assert t1.fee == pytest.approx(5.10) and t1.amount == pytest.approx(10000.0) and t1.realized_pnl is None
    assert svc.get_account(db).cash == pytest.approx(9994.90)
    h = svc.list_holdings(db)[0]
    assert h.shares == 1000.0 and h.cost_price == pytest.approx(10.0051) and h.buy_date == date(2025, 1, 2)
    svc.apply_trade(db, code="600519", side="buy", price=12, shares=500, trade_date=date(2025, 2, 3))
    h = svc.list_holdings(db)[0]
    assert h.shares == 1500.0 and h.cost_price == pytest.approx((10005.10 + 6005.06) / 1500, abs=1e-3)
    assert svc.get_account(db).cash == pytest.approx(9994.90 - 6005.06)
    t3 = svc.apply_trade(db, code="600519", side="sell", price=15, shares=500, trade_date=date(2025, 3, 3))
    assert t3.fee == pytest.approx(hd.estimate_trade_fee("sell", 15, 500))
    assert t3.realized_pnl == pytest.approx((15 - h.cost_price) * 500 - t3.fee, abs=0.01)
    assert svc.get_account(db).cash == pytest.approx(9994.90 - 6005.06 + 7500 - t3.fee, abs=0.01)
    assert svc.list_holdings(db)[0].shares == 1000.0
    svc.apply_trade(db, code="600519", side="sell", price=16, shares=1000)
    assert svc.list_holdings(db) == []
    assert len(svc.list_trades(db)) == 4
    assert svc.get_account(db).cash > 20000
    with pytest.raises(ValueError, match="可用资金不足"):
        svc.apply_trade(db, code="000001", name="平安银行", side="buy", price=100, shares=100000)
    with pytest.raises(ValueError, match="未持有"):
        svc.apply_trade(db, code="000001", side="sell", price=10, shares=100)
    svc.apply_trade(db, code="000001", name="平安银行", side="buy", price=10, shares=100)
    with pytest.raises(ValueError, match="超过持仓"):
        svc.apply_trade(db, code="000001", side="sell", price=10, shares=200)
    with pytest.raises(ValueError, match="side"):
        svc.apply_trade(db, code="000001", side="short", price=10, shares=100)


def test_hk_trade_cash_converted_and_fx_recorded(db):
    quotes = FakeQuotes(fx=0.85)
    svc = HoldingsService(quote_provider=quotes)
    svc.update_account(db, cash=100_000)
    svc.apply_trade(db, code="02601.HK", name="中国太保", side="buy", price=27, shares=1000, fee=10, trade_date=date(2026, 12, 29))
    assert svc.get_account(db).cash == pytest.approx(100_000 - 27010 * 0.85)
    h = svc.list_holdings(db)[0]
    assert h.code == "02601.HK" and h.cost_price == pytest.approx(27.01) and h.fx_rate == pytest.approx(0.85)
    trades = svc.list_trades(db)
    assert trades[0].fx_rate == pytest.approx(0.85) and trades[0].realized_pnl is None
    # 汇率变成 0.86 后再买 500 股 @28：加权成本汇率 = (27010×0.85 + (14000+7.07)×0.86) / (27010+14007.07)
    quotes.fx = 0.86
    svc.apply_trade(db, code="02601.HK", side="buy", price=28, shares=500)
    h = svc.list_holdings(db)[0]
    exp_fx = (27010 * 0.85 + (14000 + 7.07) * 0.86) / (27010 + 14000 + 7.07)
    assert h.fx_rate == pytest.approx(exp_fx, abs=1e-4)
    assert h.shares == 1500.0
    # 卖出 500 股 @30（费用按估算）：已实现盈亏 = (30 - 成本) × 500 - fee（本币）
    t = svc.apply_trade(db, code="02601.HK", side="sell", price=30, shares=500)
    assert t.realized_pnl == pytest.approx((30 - h.cost_price) * 500 - t.fee, abs=0.01)
    assert t.fx_rate == pytest.approx(0.86)
    # 没填成本的持仓：卖出已实现盈亏为 None
    svc.add_holding(db, code="02628.HK", name="中国人寿", shares=1000)
    svc.apply_trade(db, code="02628.HK", side="sell", price=23, shares=100)
    assert svc.list_trades(db)[0].realized_pnl is None


def test_account_cash_transfer_and_validation(db):
    svc = HoldingsService()
    svc.update_account(db, cash_delta=50000)
    assert svc.get_account(db).cash == pytest.approx(50000.0)
    svc.update_account(db, cash_delta=-20000)
    assert svc.get_account(db).cash == pytest.approx(30000.0)
    with pytest.raises(ValueError, match="不足"):
        svc.update_account(db, cash_delta=-40000)
    with pytest.raises(ValueError, match="不能为负"):
        svc.update_account(db, cash=-1)


# ── 服务层：ValuationService.snapshot（唯一估值出口） ───────────────────────────

def test_snapshot_with_quotes_missing_quote_and_hk_conversion(db):
    today = date(2026, 12, 29)
    db.add(Stock(code="600519", name="贵州茅台"))
    db.commit()
    quotes = FakeQuotes({"600519": {"price": 12.5, "prev_close": 12.0, "quote_time": "2026/12/29 15:00:00"}}, fx=0.85)
    market = FakeMarket({
        "600519": _bars([("2026-12-01", 10.0), ("2026-12-15", 12.0), ("2026-12-28", 11.0)]),
        "000001": _bars([("2026-12-01", 12.0), ("2026-12-15", 13.0), ("2026-12-28", 10.4)]),
    }, hk_data={"02601": _bars([("2026-12-01", 20.0), ("2026-12-15", 21.0), ("2026-12-28", 20.5)])})
    svc = ValuationService(market, quote_provider=quotes)
    hsvc = HoldingsService(quote_provider=quotes)
    hsvc.update_account(db, cash=5000)
    hsvc.add_holding(db, code="600519", shares=100, cost_price=10, buy_date=date(2026, 12, 1))
    hsvc.add_holding(db, code="000001", name="平安银行", shares=1000, cost_price=12, buy_date=date(2026, 12, 1))
    hsvc.add_holding(db, code="02601.HK", name="中国太保", shares=1000, cost_price=20, buy_date=date(2026, 12, 1))
    hsvc.add_holding(db, code="300750", name="宁德时代", shares=10, cost_price=100, buy_date=date(2026, 12, 1))
    hsvc.add_holding(db, code="511010", name="国债ETF", shares=10, cost_price=100, buy_date=date(2026, 12, 1), asset_class="bond")
    snap = svc.snapshot(db, today=today)
    by = {i["code"]: i for i in snap["items"]}
    # 600519：实时价 12.5 覆盖日线，峰值仍是 12.5（实时价创新高）
    assert by["600519"]["price"] == pytest.approx(12.5) and by["600519"]["realtime"] is True
    assert by["600519"]["peak_price"] == pytest.approx(12.5) and by["600519"]["drawdown_pct"] == 0.0
    assert by["600519"]["today_pnl"] == pytest.approx(100 * (12.5 - 12.0))
    # 000001：无实时行情 → 用日线收盘 10.4，峰值 13 → 回撤 -20%
    assert by["000001"]["price"] == pytest.approx(10.4) and by["000001"]["realtime"] is False
    assert by["000001"]["peak_price"] == pytest.approx(13.0) and by["000001"]["drawdown_pct"] == pytest.approx(-20.0)
    # 港股：成本汇率按记账时的 0.85；市值按今日 0.85；人民币盈亏 = 1000×(20.5−20)×0.85
    hk = by["02601.HK"]
    assert hk["currency"] == "HKD" and hk["fx_rate"] == 0.85 and hk["cost_fx_rate"] == 0.85
    assert hk["market_value_cny"] == pytest.approx(1000 * 20.5 * 0.85)
    assert hk["pnl_cny"] == pytest.approx(1000 * 0.5 * 0.85)
    # 300750：无行情 → 缺行情；债券 511010 也计入 by_class
    assert by["300750"]["price"] is None and by["300750"]["quote_error"]
    sm = snap["summary"]
    assert sm["by_class"]["stock"] == pytest.approx(100 * 12.5 + 1000 * 10.4 + 1000 * 20.5 * 0.85)
    assert sm["by_class"]["bond"] == 0.0 and sm["missing_quotes"] == 2   # 300750 + 511010 无行情
    assert sm["cash"] == 5000.0 and snap["account"] == {"cash": 5000.0}
    assert snap["fx"] == {"HKDCNY": 0.85, "source": "腾讯实时"}
    # 行情服务对港股按 5 位代码、从买入日起请求
    assert ("02601", date(2026, 12, 1), today) in market.hk_calls
    # 没有实时汇率 → 兜底默认汇率
    svc.quote_provider = FakeQuotes({}, fx=None)
    snap2 = svc.snapshot(db, today=today)
    assert snap2["fx"] == {"HKDCNY": hd.DEFAULT_HKD_CNY, "source": "默认"}


# ── HTTP 接口 / 前端契约 ─────────────────────────────────────────────────────────

def _reload_app_modules() -> None:
    for key in list(sys.modules):
        if key != "app" and key.startswith("app."):
            sys.modules.pop(key, None)


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_url = "sqlite:///" + str((tmp_path / "holdings_http.db").resolve()).replace("\\", "/")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SKIP_AI_API", "1")
    monkeypatch.chdir(PROJECT_ROOT)
    _reload_app_modules()
    from app.config import get_settings

    get_settings.cache_clear()
    from fastapi.testclient import TestClient

    from app.main import analysis_service, app, holdings_service, valuation_service

    monkeypatch.setattr(analysis_service, "_maintenance_loop", lambda: None)
    today = __import__("app.utils", fromlist=["calendar_today"]).calendar_today()
    rows = _bars([(today - timedelta(days=20), 10.0), (today - timedelta(days=5), 12.0), (today, 10.2)])
    fake_market = FakeMarket({"600519": rows, "000001": rows})
    monkeypatch.setattr(valuation_service, "market", fake_market)
    monkeypatch.setattr(valuation_service, "quote_provider", None)
    monkeypatch.setattr(holdings_service, "quote_provider", None)
    with TestClient(app) as c:
        yield c
    from app.config import get_settings as live_settings

    live_settings.cache_clear()


def test_http_holdings_flow(client):
    home = client.get("/")
    assert home.status_code == 200
    html = home.text
    for token in ['data-page="holdings"', 'id="page-holdings"', 'id="hd-summary"', 'id="hd-tbody"',
                  'id="hd-add-btn"', 'id="hd-buy-btn"', 'id="hd-sell-btn"', 'id="hd-cash-btn"', 'id="hd-policy-btn"',
                  'id="modal-hd-holding"', 'id="modal-hd-trade"', 'id="modal-hd-cash"', 'id="modal-thesis"',
                  'id="modal-policy"', 'id="hd-holding-class"', 'id="hd-trades-tbody"', "银证转账"]:
        assert token in html, token
    # 旧的「止盈线 / 触发止盈 / 默认止盈回撤」默认行为已移除
    for gone in ('id="hd-default-trail"', 'id="hd-holding-trail"', "触发止盈", "默认止盈回撤"):
        assert gone not in html, gone
    # 提醒中心页面与顶栏未读提醒
    for token in ['data-page="alerts"', 'id="page-alerts"', 'id="alert-bell-btn"', 'id="alert-bell-count"',
                  'id="alerts-policy-card"', 'id="alerts-list"', 'id="alerts-evaluate-btn"', 'id="alerts-filter"',
                  'id="modal-policy"', 'id="thesis-buy-reason"', 'id="thesis-sell-conditions"']:
        assert token in html, token

    r = client.get("/api/holdings")
    assert r.status_code == 200
    snap = r.json()
    assert snap["summary"]["count"] == 0 and snap["summary"]["total_assets"] == 0.0
    assert "triggered_count" not in snap["summary"]
    assert snap["account"] == {"cash": 0.0}

    r = client.patch("/api/holdings/account", json={"cash_delta": 1_000_000})
    assert r.status_code == 200 and r.json() == {"cash": 1_000_000.0}
    r = client.post("/api/holdings/trades", json={"code": "600519", "side": "buy", "price": 10, "shares": 1000,
                                                   "trade_date": "2026-01-05", "note": "首笔"})
    assert r.status_code == 200, r.text
    trade = r.json()
    assert trade["fee"] == pytest.approx(5.10) and trade["side"] == "buy" and trade["fx_rate"] is None
    snap = client.get("/api/holdings").json()
    assert snap["summary"]["count"] == 1
    item = snap["items"][0]
    assert item["code"] == "600519" and item["price"] == pytest.approx(10.2)
    assert item["peak_price"] == pytest.approx(12.0) and item["drawdown_pct"] == pytest.approx(-15.0)
    assert "triggered" not in item and "threshold_pct" not in item
    assert snap["summary"]["today_pnl"] == pytest.approx(1000 * (10.2 - 12.0))
    assert snap["summary"]["missing_quotes"] == 0
    # 手工添加 000001（债券类别）
    r = client.post("/api/holdings", json={"code": "sz000001", "name": "平安银行", "shares": 500, "cost_price": 11,
                                           "asset_class": "bond", "buy_date": "2026-01-05"})
    assert r.status_code == 200, r.text
    hid = r.json()["id"]
    assert r.json()["code"] == "000001" and r.json()["asset_class"] == "bond"
    r = client.post("/api/holdings", json={"code": "000001", "shares": 1, "cost_price": 1})
    assert r.status_code == 400
    r = client.patch(f"/api/holdings/{hid}", json={"shares": 600, "asset_class": "stock", "cost_price": None, "note": "改"})
    assert r.status_code == 200 and r.json()["shares"] == 600.0 and r.json()["cost_price"] is None and r.json()["asset_class"] == "stock"
    r = client.patch("/api/holdings/9999", json={"shares": 1})
    assert r.status_code == 404
    r = client.post("/api/holdings/trades", json={"code": "600519", "side": "sell", "price": 12, "shares": 100})
    assert r.status_code == 200 and r.json()["realized_pnl"] is not None
    r = client.post("/api/holdings/trades", json={"code": "600519", "side": "buy", "price": 1000, "shares": 100000})
    assert r.status_code == 400 and "可用资金不足" in r.json()["detail"]
    r = client.post("/api/holdings/trades", json={"code": "600519", "side": "sell", "price": 10, "shares": 100000})
    assert r.status_code == 400
    r = client.patch("/api/holdings/account", json={"cash": 1234.5})
    assert r.status_code == 200 and r.json() == {"cash": 1234.5}
    r = client.patch("/api/holdings/account", json={"cash_delta": -999999})
    assert r.status_code == 400
    r = client.get("/api/holdings/trades")
    assert r.status_code == 200 and len(r.json()) == 2
    r = client.delete(f"/api/holdings/{hid}")
    assert r.status_code == 200
    assert client.get("/api/holdings").json()["summary"]["count"] == 1


def test_app_js_wires_holdings_and_alerts_pages():
    js = (PROJECT_ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for token in ["function loadHoldings", "function renderHoldings", "function openHoldingModal", "function openTradeModal",
                  "function doSubmitTrade", "function openCashModal", "function doSubmitCash", "function hdEstimateFee",
                  "function hdNormalizeCode", "GET('/holdings')", "POST('/holdings/trades'", "PATCH('/holdings/account'",
                  "data-hd-act", "data-hd-act=\"thesis\"", "page === 'holdings'",
                  "function loadAlerts", "function renderAlerts", "function renderAlertCard", "function renderAlertFacts",
                  "function openThesisModal", "function saveThesis", "function openPolicyModal", "function savePolicy",
                  "function acknowledgeAlert", "POST('/alerts/evaluate'", "GET('/alerts')", "'/alerts/' + id + '/ack'",
                  "'/theses/' + encodeURIComponent(code)", "PATCH('/policy'", "page === 'alerts'", "alert-bell-btn",
                  "data-alert-act"]:
        assert token in js, token
    # 旧的默认止盈回撤控件/处理函数已移除
    for gone in ("saveDefaultTrail", "hd-default-trail", "hd-holding-trail", "触发止盈"):
        assert gone not in js, gone
    assert "hd-tbody" in js and "hd-trades-tbody" in js and "alerts-list" in js


def test_js_holding_helpers_match_backend():
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("需要 node")
    harness = r"""
const fs = require('fs'); const vm = require('vm');
const stubEl = () => ({ value: '', textContent: '', innerHTML: '', style: {}, classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, querySelectorAll: () => [], querySelector: () => null, options: [] });
const document = { addEventListener() {}, getElementById: () => null, querySelectorAll: () => [], querySelector: () => null, createElement: stubEl };
const ctx = vm.createContext({ document, window: {}, console, setTimeout, clearTimeout, setInterval, clearInterval, URLSearchParams, Intl, Date, Map, Set, Number, String, Math, JSON, Array, Object, RegExp, TextDecoder });
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
const out = {};
for (const [name, expr] of Object.entries(cases)) { try { out[name] = vm.runInContext(expr, ctx); } catch (e) { out[name] = { error: String(e) }; } }
process.stdout.write(JSON.stringify(out));
"""
    cases = {
        "fee_buy_10_1000": "hdEstimateFee('buy', 10, 1000)",
        "fee_sell_10_1000": "hdEstimateFee('sell', 10, 1000)",
        "fee_buy_100_10000": "hdEstimateFee('buy', 100, 10000)",
        "fee_sell_100_10000": "hdEstimateFee('sell', 100, 10000)",
        "code_sh": "hdNormalizeCode('sh600519')",
        "code_sz_upper": "hdNormalizeCode('SZ000001')",
        "code_dot0": "hdNormalizeCode('600519.0')",
        "code_short": "hdNormalizeCode('2594')",
        "code_bad": "hdNormalizeCode('abc')",
        "code_hk_suffix": "hdNormalizeCode('02601.hk')",
        "code_hk_prefix": "hdNormalizeCode('hk02628')",
        "code_hk_bare": "hdNormalizeCode('02601')",
        "hk_flag": "[hdIsHk('02601.HK'), hdIsHk('601318'), hdIsHk('hk02628')]",
        "hk_money": "hdMoney(1234.5, '02601.HK', 2, true)",
    }
    proc = subprocess.run([node, "-e", harness, str(PROJECT_ROOT / "app" / "static" / "app.js")],
                          input=json.dumps(cases), capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["fee_buy_10_1000"] == pytest.approx(hd.estimate_trade_fee("buy", 10, 1000))
    assert out["fee_sell_10_1000"] == pytest.approx(hd.estimate_trade_fee("sell", 10, 1000))
    assert out["fee_buy_100_10000"] == pytest.approx(hd.estimate_trade_fee("buy", 100, 10000))
    assert out["fee_sell_100_10000"] == pytest.approx(hd.estimate_trade_fee("sell", 100, 10000))
    for k, raw in [("code_sh", "sh600519"), ("code_sz_upper", "SZ000001"), ("code_dot0", "600519.0"),
                   ("code_short", "2594")]:
        assert out[k] == hd.normalize_holding_code(raw), k
    assert out["code_bad"] == ""
    for k, raw in [("code_hk_suffix", "02601.hk"), ("code_hk_prefix", "hk02628")]:
        assert out[k] == hd.normalize_holding_code(raw), k
    assert out["code_hk_suffix"] == "02601.HK" and out["code_hk_prefix"] == "02628.HK"
    assert out["code_hk_bare"] == "002601"
    assert out["hk_flag"] == [True, False, True]
    assert out["hk_money"] == "+HK$1,234.50"
