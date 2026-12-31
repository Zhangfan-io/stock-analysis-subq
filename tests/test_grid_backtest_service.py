# -*- coding: utf-8 -*-
"""网格策略接入现有回测环境：BacktestService 组合回测、清单 payload 分发、基准/明细/曲线兼容。全部离线。"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.services.backtest_service import BacktestService
from app.services.csv_backtest import resolve_csv_portfolio_line_items, run_portfolio_backtest_from_payload
from app.services.grid_strategy import GRID_PAYLOAD_KEYS
from app.services.market_service import MarketDataService
from tests.synthetic_market import SyntheticMarketDataService

ZERO_FEES = dict(commission_rate=0.0, commission_min=0.0, transfer_rate=0.0, stamp_old=0.0, stamp_new=0.0, slippage=0.0)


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
    return pd.DataFrame({
        "日期": pd.to_datetime([r[0] for r in rows]),
        "开盘": [r[1] for r in rows], "最高": [r[2] for r in rows],
        "最低": [r[3] for r in rows], "收盘": [r[4] for r in rows], "成交量": 1.0,
    })


STOCK_ROWS = [
    ("2024-01-02", 10.0, 10.2, 9.90, 10.0),
    ("2024-01-03", 9.20, 9.30, 8.95, 9.10),
    ("2024-01-04", 8.20, 8.30, 8.05, 8.20),
    ("2024-01-05", 12.5, 12.9, 12.4, 12.7),
    ("2024-01-08", 12.0, 12.2, 11.9, 12.0),
]
INDEX_ROWS = [
    ("2024-01-02", 1000, 1010, 995, 1000),
    ("2024-01-03", 1000, 1025, 998, 1020),
    ("2024-01-04", 1020, 1035, 1015, 1030),
    ("2024-01-05", 1030, 1045, 1025, 1040),
    ("2024-01-08", 1040, 1055, 1035, 1050),
]
BASE_PAYLOAD = dict(
    buy_trade_date="2024-01-02", exit_trade_date="2024-01-08", initial_capital=70000,
    benchmark_code="000300", grid_gap=0.10, grid_levels=3, mult=2.0, single_cap=0.05,
    init_exposure=0.05, max_exposure=1.0, take_profit=0.5, after_exit="retire", lot=1, **ZERO_FEES,
)
# 服务层直接调用只接受 GridParams 字段；payload 路径才混着买入日/资金/基准等顶层字段
GRID_PARAMS = {k: v for k, v in BASE_PAYLOAD.items() if k in GRID_PAYLOAD_KEYS}


class PathMarket(MarketDataService):
    """固定路径的假行情：不走网络、不读磁盘缓存。"""

    def __init__(self, stocks: dict[str, list]):
        self.stocks = stocks
        self.calls: list[str] = []

    def fetch_history(self, stock_code: str, start: date, end: date) -> pd.DataFrame:
        self.calls.append(stock_code)
        rows = self.stocks.get(stock_code)
        return _bars(rows) if rows is not None else pd.DataFrame()

    def fetch_benchmark_history(self, benchmark_code: str, start: date, end: date) -> pd.DataFrame:
        return _bars(INDEX_ROWS)


@pytest.fixture
def svc():
    return BacktestService(PathMarket({"600001": STOCK_ROWS}))


def _item(code="600001", name="测试", score=None):
    d = {"kind": "stock", "stock_code": code, "stock_name": name}
    if score is not None:
        d["composite_score"] = score
    return d


# ── 服务层 ────────────────────────────────────────────────────────────────
def test_grid_service_full_result_matches_hand_calc(svc, db):
    res = svc.run_grid_portfolio_backtest(
        db, [_item()], buy_trade_date=date(2024, 1, 2), exit_trade_date=date(2024, 1, 8),
        benchmark_code="000300", initial_capital=70000, params=GRID_PARAMS, curve_granularity="day",
    )
    assert res["strategy"] == "grid_target" and res["weight_mode"] == "grid" and res["cancelled"] is False
    assert res["buy_trade_date"] == "2024-01-02" and res["exit_trade_date"] == "2024-01-08"
    # 策略：+2.49%；基准：1000 开盘 → 1050 收盘 = +5.0%；超额 = -2.51pp
    assert res["final_capital"] == pytest.approx(71745.8, abs=0.1)
    assert res["final_return_pct"] == pytest.approx(2.49, abs=0.01)
    assert res["benchmark_return_pct"] == pytest.approx(5.0, abs=0.01)
    assert res["excess_return_pct"] == pytest.approx(res["final_return_pct"] - res["benchmark_return_pct"], abs=0.01)
    assert res["benchmark_code"] == "000300" and res["max_drawdown_pct"] is not None and res["trough_date"]
    assert res["annualized_return_pct"] is None          # 只有 6 个自然日，按项目口径不年化
    # 曲线：首末日期 + 基准点齐全
    curve = res["curve"]
    assert curve[0]["date"] == "2024-01-02" and curve[-1]["date"] == "2024-01-08"
    assert all("benchmark_value" in p and "portfolio_return_pct" in p for p in curve)
    assert curve[-1]["benchmark_value"] == pytest.approx(70000 * 1.05, abs=1)
    # 网格专属字段
    assert res["grid_params"]["grid_gap"] == 0.10 and res["grid_params"]["take_profit"] == 0.5
    assert len(res["exits"]) == 1 and res["exits"][0]["return_pct"] == pytest.approx(50.0, abs=0.05)
    assert len([t for t in res["trades"] if t["side"] == "buy"]) == 3
    detail = [d for d in res["details"] if d["stock_code"] == "600001"][0]
    assert detail["status"] == "completed" and detail["return_pct"] == pytest.approx(50.0, abs=0.05)
    assert detail["first_buy_date"] == "2024-01-02" and detail["exit_trade_date"] == "2024-01-05"
    assert detail["signal"] == "网格" and detail["error"] is None
    # 与既有组合回测明细同名的兼容字段（前端表格/导出直接用）
    assert detail["buy_trade_date"] == "2024-01-02" and detail["weight_pct"] == pytest.approx(4.99, abs=0.02)
    assert detail["benchmark_return_pct"] is None
    assert detail["final_capital"] - detail["allocated_capital"] == pytest.approx(detail["total_pnl"], abs=0.01)
    m = res["metrics"]
    assert m["n_exits"] == 1 and m["positions_n"] == 1 and m["max_single_cost_pct"] <= 5.0
    assert res["eligibility"]["n_ok"] == 1 and res["eligibility"]["n_failed"] == 0


def test_grid_service_default_end_date_uses_latest_bar(svc, db):
    res = svc.run_grid_portfolio_backtest(db, [_item()], buy_trade_date=date(2024, 1, 2), initial_capital=70000,
                                          params={"grid_gap": 0.10, "grid_levels": 3, "take_profit": 0.5, "after_exit": "retire", "lot": 1, **ZERO_FEES})
    assert res["exit_trade_date"] == "2024-01-08"
    assert res["benchmark_return_pct"] == pytest.approx(5.0, abs=0.01)


def test_grid_service_failed_items_are_listed_not_fatal(db):
    market = PathMarket({"600001": STOCK_ROWS})
    svc = BacktestService(market)
    res = svc.run_grid_portfolio_backtest(
        db, [_item("600001"), _item("999999", "没行情"), {"kind": "stock", "stock_code": "bad-code"}, {"kind": "report", "report_id": 12345}],
        buy_trade_date=date(2024, 1, 2), exit_trade_date=date(2024, 1, 8), initial_capital=70000, params=GRID_PARAMS,
    )
    failed = [d for d in res["details"] if d["status"] == "failed"]
    assert len(failed) == 3
    assert {f["error"] for f in failed} >= {"未获取到行情数据", "报告不存在或已删除"}
    assert res["positions_n"] == 1 and res["eligibility"]["n_failed"] == 3


def test_grid_service_validation_errors(db):
    svc = BacktestService(PathMarket({"600001": STOCK_ROWS}))
    with pytest.raises(ValueError, match="买入日期"):
        svc.run_grid_portfolio_backtest(db, [_item()], initial_capital=70000, params=GRID_PARAMS)
    with pytest.raises(ValueError, match="回测清单为空"):
        svc.run_grid_portfolio_backtest(db, [], buy_trade_date=date(2024, 1, 2), params=GRID_PARAMS)
    with pytest.raises(ValueError, match="未知的网格策略参数"):
        svc.run_grid_portfolio_backtest(db, [_item()], buy_trade_date=date(2024, 1, 2), params={"grid_gapx": 0.05})
    with pytest.raises(ValueError, match="curve_granularity"):
        svc.run_grid_portfolio_backtest(db, [_item()], buy_trade_date=date(2024, 1, 2), params=GRID_PARAMS, curve_granularity="hour")
    with pytest.raises(ValueError, match="没有可用"):
        svc.run_grid_portfolio_backtest(db, [{"kind": "stock", "stock_code": "!!"}], buy_trade_date=date(2024, 1, 2), params=GRID_PARAMS)
    with pytest.raises(ValueError, match="未获取到任何可用行情"):
        svc.run_grid_portfolio_backtest(db, [_item("600002")], buy_trade_date=date(2024, 1, 2), params=GRID_PARAMS)


def test_grid_service_accepts_report_line_items(db):
    # 用一份最小的库内报告项：报告不存在时给出失败明细，不影响其它代码项回测
    svc = BacktestService(PathMarket({"600001": STOCK_ROWS}))
    res = svc.run_grid_portfolio_backtest(
        db, [{"kind": "report", "report_id": 999}, _item("600001")], buy_trade_date=date(2024, 1, 2),
        exit_trade_date=date(2024, 1, 8), initial_capital=70000, params=GRID_PARAMS,
    )
    assert res["positions_n"] == 1 and res["eligibility"]["n_failed"] == 1


# ── 清单 payload 分发（异步 run-csv 任务共用） ─────────────────────────────
def test_payload_dispatch_grid_and_param_overrides(db):
    svc = BacktestService(PathMarket({"600001": STOCK_ROWS}))
    payload = {"strategy": "grid", "portfolio_line_items": [_item()], **BASE_PAYLOAD}
    res = run_portfolio_backtest_from_payload(db, payload, backtest_service=svc)
    assert res["strategy"] == "grid_target" and res["final_capital"] == pytest.approx(71745.8, abs=0.1)

    # 嵌套 grid_params 覆盖平铺参数；显式 take_profit=None → 永不卖出
    payload2 = {"strategy": "grid", "portfolio_line_items": [_item()], **BASE_PAYLOAD,
                "grid_params": {"take_profit": None, "after_exit": "reenter"}}
    res2 = run_portfolio_backtest_from_payload(db, payload2, backtest_service=svc)
    assert res2["grid_params"]["take_profit"] is None and res2["grid_params"]["after_exit"] == "reenter"
    assert res2["exits"] == [] and res2["trades"][-1]["side"] == "buy"

    # 自定义买入日期的字符串可以正常解析；未知策略名 / 未知参数报错
    with pytest.raises(ValueError, match="strategy"):
        run_portfolio_backtest_from_payload(db, {"strategy": "magic", "portfolio_line_items": [_item()], **BASE_PAYLOAD}, backtest_service=svc)
    with pytest.raises(ValueError, match="未知的网格策略参数"):
        run_portfolio_backtest_from_payload(db, {"strategy": "grid", "portfolio_line_items": [_item()], **BASE_PAYLOAD, "grid": {"nope": 1}}, backtest_service=svc)
    with pytest.raises(ValueError, match="买入日期"):
        bad = {**BASE_PAYLOAD, "strategy": "grid", "portfolio_line_items": [_item()]}
        bad["buy_trade_date"] = None
        run_portfolio_backtest_from_payload(db, bad, backtest_service=svc)


def test_payload_grid_from_csv_resolved_items(db):
    """CSV 页签路径：只有代码行的 CSV 先解析成清单项，再按 strategy=grid 走网格回测。"""
    svc = BacktestService(PathMarket({"600001": STOCK_ROWS}))
    items, _ = resolve_csv_portfolio_line_items(db, "代码,名称\n600001,测试\n")
    assert items and items[0]["kind"] == "stock" and items[0]["stock_code"] == "600001"
    payload = {"strategy": "grid", "portfolio_line_items": items, **BASE_PAYLOAD}
    res = run_portfolio_backtest_from_payload(db, payload, backtest_service=svc)
    assert res["strategy"] == "grid_target" and res["positions_n"] == 1
    assert len(res["exits"]) == 1 and res["final_return_pct"] == pytest.approx(2.49, abs=0.01)


# ── 与现有合成行情服务的兼容（HTTP 路由用同一入口） ────────────────────────
def test_grid_service_with_synthetic_market_service(db):
    svc = BacktestService(SyntheticMarketDataService())
    buy = date.today() - timedelta(days=420)
    res = svc.run_grid_portfolio_backtest(
        db, [_item("600519", "贵州茅台"), _item("000858", "五粮液")], buy_trade_date=buy,
        initial_capital=200000, params={"grid_levels": 2, "grid_gap": 0.05, "take_profit": 0.2, "lot": 1},
        curve_granularity="month",
    )
    assert res["strategy"] == "grid_target" and res["positions_n"] == 2
    assert res["curve_granularity"] == "month" and len(res["curve"]) >= 2
    assert res["benchmark_return_pct"] is not None and res["final_capital"] > 0
    assert res["final_return_pct"] == pytest.approx((res["final_capital"] / 200000 - 1) * 100, abs=0.05)


def test_grid_request_schema_defaults():
    from app.schemas import GridBacktestRequest

    req = GridBacktestRequest(buy_trade_date="2024-01-02", codes=["600519"], grid_gap=0.08)
    assert req.buy_trade_date == date(2024, 1, 2) and req.initial_capital == 1_000_000.0 and req.grid_gap == 0.08
    assert req.take_profit is None and req.grid_params is None   # 平铺缺省不覆盖默认 0.5，见 main.run_grid_backtest
