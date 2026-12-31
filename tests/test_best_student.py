# -*- coding: utf-8 -*-
"""优等生策略：固定 N 只 · 持有不变 · 实际分红按市值再投 · 长期持有；可选出退/再平衡/行业上限。全部离线。"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.services import best_student as bs
from app.services import dividends as dv
from app.services import portfolio_curve
from app.services.backtest_presets import BACKTEST_PRESETS, get_preset
from app.services.backtest_service import BacktestService
from app.services.csv_backtest import run_portfolio_backtest_from_payload
from app.services.market_service import MarketDataService

ZERO = dict(commission_rate=0.0, commission_min=0.0, transfer_rate=0.0, slippage=0.0, stamp_old=0.0, stamp_new=0.0)


def _bars(rows):
    return pd.DataFrame({
        "日期": pd.to_datetime([r[0] for r in rows]),
        "开盘": [r[1] for r in rows], "最高": [r[2] for r in rows],
        "最低": [r[3] for r in rows], "收盘": [r[4] for r in rows], "成交量": 1.0,
    })


def _p(**kw):
    base = dict(hold_years=10.0, **ZERO)
    base.update(kw)
    return bs.BestStudentParams(**base)


# 两只股票、无分红事件（= 只用价格）：A 10→20 翻倍、B 20→24
ROWS_A = [("2024-01-02", 10, 10, 10, 10), ("2024-03-29", 20, 20, 20, 20), ("2024-06-28", 20, 20, 20, 20),
          ("2024-07-01", 20, 20, 20, 20)]
ROWS_B = [("2024-01-02", 20, 20, 20, 20), ("2024-03-29", 20, 20, 20, 20), ("2024-06-28", 24, 24, 24, 24),
          ("2024-07-01", 24, 24, 24, 24)]


@pytest.fixture(autouse=True)
def _no_dividend_events(monkeypatch):
    """这些用例用合成代码（600001/600002 等）：把真实分红事件表清空，避免合成行情撞上真实派息。"""
    monkeypatch.setattr(dv, "load_events", lambda *a, **k: pd.DataFrame(
        {"code": pd.Series(dtype=str), "ex_date": pd.Series(dtype="datetime64[ns]"),
         "cash_per_share": pd.Series(dtype=float), "bonus_per_share": pd.Series(dtype=float)}))


# ── 参数与工具 ──────────────────────────────────────────────────────────────
def test_params_validation_and_mapping():
    p = bs.params_from_mapping({"hold_years": "10", "reinvest_target": "cash"})
    assert p.hold_years == 10.0 and p.reinvest_target == "cash"
    with pytest.raises(ValueError, match="未知的优等生策略参数"):
        bs.params_from_mapping({"dividend": 0.03})
    with pytest.raises(ValueError, match="reinvest_target"):
        bs.validate_params(_p(reinvest_target="magic"))
    with pytest.raises(ValueError, match="hold_years"):
        bs.validate_params(_p(hold_years=0))
    with pytest.raises(ValueError, match="industry_cap"):
        bs.validate_params(_p(industry_cap=0))


# ── 纯函数引擎 ──────────────────────────────────────────────────────────────
def test_equal_weight_entry_and_no_rebalancing_weights_drift():
    # 不分红事件 = 只用价格：A 翻倍、B 20→24 → 等权 5000/5000 → 10000+4000=14000 等：500×20 + 250×24 = 16000 (+60%)
    res = bs.run_best_student_portfolio({"AAA": _bars(ROWS_A), "BBB": _bars(ROWS_B)}, start_date=date(2024, 1, 2),
                                        end_date=date(2024, 7, 1), initial_capital=10000, params=_p(),
                                        names={"AAA": "甲", "BBB": "乙"}, curve_granularity="day")
    m = res["metrics"]
    buys = {t["code"]: t for t in res["trades"]}
    assert buys["AAA"]["shares"] == pytest.approx(500.0) and buys["BBB"]["shares"] == pytest.approx(250.0)
    assert m["n_buy_trades"] == 2 and m["fees_total"] == 0.0 and m["dividend_total"] == 0.0
    final = 500 * 20 + 250 * 24
    assert m["final_capital"] == pytest.approx(final, abs=0.05)
    assert m["final_return_pct"] == pytest.approx((final / 10000 - 1) * 100, abs=0.01)
    # 不再平衡：A 权重漂移到 10000/16000 = 62.5%
    det = {d["stock_code"]: d for d in res["details"]}
    assert det["AAA"]["end_market_value"] / final == pytest.approx(0.625, abs=1e-3)
    assert det["AAA"]["return_pct"] == pytest.approx(100.0) and det["BBB"]["return_pct"] == pytest.approx(20.0)
    assert m["win_rate_pct"] == 100.0 and m["positions_n"] == 2


def test_entry_fees_and_slippage_reduce_initial_shares():
    rows = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 11, 11, 11, 11)]
    p = bs.BestStudentParams(hold_years=10.0, commission_rate=0.001, commission_min=5.0, transfer_rate=0.0, slippage=0.01,
                             stamp_old=0.0, stamp_new=0.0)
    res = bs.run_best_student_portfolio({"AAA": _bars(rows)}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 3),
                                        initial_capital=10000, params=p, curve_granularity="day")
    fill = 10 * 1.01
    sh = res["trades"][0]["shares"]
    # 佣金 0.1% × 约 9990 = 9.99（> 最低 5 元）；份额 = (10000 − 佣金) / 成交价
    assert res["trades"][0]["price"] == pytest.approx(fill)
    assert res["metrics"]["fees_total"] == pytest.approx(9.99, abs=0.02)
    assert sh == pytest.approx((10000 - res["metrics"]["fees_total"]) / fill, rel=1e-4)
    assert res["metrics"]["final_capital"] == pytest.approx(sh * 11.0, abs=0.05)


def test_empty_and_cancel_and_curve_contract():
    p = _p()
    r0 = bs.run_best_student_portfolio({}, start_date=date(2024, 1, 2), end_date=date(2024, 7, 1), initial_capital=10000, params=p)
    assert r0["metrics"]["error"] == "无可用行情" and r0["curve"] == []
    r1 = bs.run_best_student_portfolio({"AAA": _bars(ROWS_A)}, start_date=date(2024, 1, 2), end_date=date(2024, 7, 1),
                                       initial_capital=10000, params=p, cancel_requested=lambda: True)
    assert r1["cancelled"] is True
    r2 = bs.run_best_student_portfolio({"AAA": _bars(ROWS_A), "BBB": _bars(ROWS_B)}, start_date=date(2024, 1, 2),
                                       end_date=date(2024, 7, 1), initial_capital=10000, params=p, curve_granularity="day")
    dates = [c["date"] for c in r2["curve"]]
    assert dates[0] == "2024-01-02" and dates[-1] == "2024-07-01" and r2["curve_points_total"] == 4
    assert r2["metrics"]["max_drawdown_pct"] is not None and r2["metrics"]["trough_date"] == "2024-01-02"


def test_period_schedule_mask():
    cal = pd.DatetimeIndex(pd.to_datetime(["2024-01-02", "2024-01-31", "2024-02-29", "2024-03-29", "2024-04-30",
                                           "2024-06-28", "2024-07-01"]))
    m4 = bs._reinvest_day_mask(cal.to_numpy(), 4)
    assert [str(cal[i].date()) for i in m4.nonzero()[0]] == ["2024-03-29", "2024-06-28"]
    m12 = bs._reinvest_day_mask(cal.to_numpy(), 12)
    assert [str(cal[i].date()) for i in m12.nonzero()[0]] == ["2024-01-31", "2024-02-29", "2024-03-29", "2024-04-30", "2024-06-28"]
    m2 = bs._reinvest_day_mask(cal.to_numpy(), 2)
    assert [str(cal[i].date()) for i in m2.nonzero()[0]] == ["2024-06-28"]


# ── 退出 / 再平衡 / 个股移动止盈 / 行业上限 ──────────────────────────────────
def _run1(rows, **kw):
    return bs.run_best_student_portfolio({"AAA": _bars(rows)}, start_date=pd.Timestamp(rows[0][0]).date(),
                                         end_date=pd.Timestamp(rows[-1][0]).date(), initial_capital=10000, params=_p(**kw),
                                         curve_granularity="day")


def test_portfolio_take_profit_full_and_partial():
    rows = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 16, 16, 16, 16), ("2024-01-04", 8, 8, 8, 8)]
    r = _run1(rows, take_profit_pct=0.5, take_profit_fraction=1.0)
    assert len(r["exit_events"]) == 1 and r["exit_events"][0]["date"] == "2024-01-03"
    assert r["exit_events"][0]["reason"] == "take_profit" and r["exit_events"][0]["portfolio_return_pct"] == pytest.approx(60.0)
    assert r["metrics"]["final_capital"] == pytest.approx(16000) and r["daily"][-1]["equity"] == pytest.approx(16000)
    assert r["details"][0]["end_shares"] == 0
    r2 = _run1(rows, take_profit_pct=0.5, take_profit_fraction=0.5)
    assert len(r2["exit_events"]) == 1 and r2["exit_events"][0]["fraction"] == 0.5
    assert r2["metrics"]["final_capital"] == pytest.approx(12000) and r2["details"][0]["end_shares"] == pytest.approx(500.0)


def test_trailing_stop_exits_after_drawdown_from_peak():
    rows = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 20, 20, 20, 20), ("2024-01-04", 15, 15, 15, 15),
            ("2024-01-05", 19, 19, 19, 19)]
    r = _run1(rows, trailing_stop_pct=0.20)
    assert len(r["exit_events"]) == 1 and r["exit_events"][0]["reason"] == "trailing_stop"
    assert r["exit_events"][0]["date"] == "2024-01-04" and r["exit_events"][0]["portfolio_return_pct"] == pytest.approx(50.0)
    assert r["metrics"]["final_capital"] == pytest.approx(15000)
    r2 = _run1(rows, trailing_stop_pct=0.30)
    assert r2["exit_events"] == [] and r2["metrics"]["final_capital"] == pytest.approx(19000)


def test_stock_trailing_stop_protects_profit_and_never_sells_at_loss():
    # A：10 → 12（浮盈 20%）→ 10.8（自高点回撤 10%，仍高于成本）→ 10.5；B 恒 10
    a = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 12, 12, 12, 12), ("2024-01-04", 10.8, 10.8, 10.8, 10.8),
         ("2024-01-05", 10.5, 10.5, 10.5, 10.5)]
    b = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 10, 10, 10, 10), ("2024-01-04", 10, 10, 10, 10),
         ("2024-01-05", 10, 10, 10, 10)]
    r = bs.run_best_student_portfolio({"AAA": _bars(a), "BBB": _bars(b)}, start_date=date(2024, 1, 2),
                                      end_date=date(2024, 1, 5), initial_capital=10000,
                                      params=_p(stock_trailing_stop_pct=0.10), curve_granularity="day")
    # A 500 股@10，最高 12；01-04 收 10.8 = 12×0.9 → 盈利保护型移动止盈：卖 A 得 5400 现金；B 继续持有 5000
    assert len(r["stock_exits"]) == 1 and r["stock_exits"][0]["code"] == "AAA"
    assert r["stock_exits"][0]["date"] == "2024-01-04" and r["stock_exits"][0]["proceeds"] == pytest.approx(5400.0)
    assert r["stock_exits"][0]["drawdown_pct"] == pytest.approx(-10.0)
    assert r["metrics"]["n_stock_exits"] == 1 and r["exit_events"] == []
    det = {d["stock_code"]: d for d in r["details"]}
    assert det["AAA"]["end_shares"] == 0.0 and det["BBB"]["end_shares"] == 500.0
    # 01-04 起现金 5400 + B 5000 = 10400；01-05 A 继续跌到 10.5 也不再持有/不再买回
    assert r["metrics"]["final_capital"] == pytest.approx(10400.0, abs=0.05)
    # 不启用：A 跌到 10.5 → 500×10.5 + 5000 = 10250
    r0 = bs.run_best_student_portfolio({"AAA": _bars(a), "BBB": _bars(b)}, start_date=date(2024, 1, 2),
                                       end_date=date(2024, 1, 5), initial_capital=10000, params=_p(), curve_granularity="day")
    assert r0["metrics"]["final_capital"] == pytest.approx(10250.0, abs=0.05)
    # 回撤阈值放宽到 25%（10.8 > 12×0.75=9.0）→ 不触发
    r2 = bs.run_best_student_portfolio({"AAA": _bars(a), "BBB": _bars(b)}, start_date=date(2024, 1, 2),
                                       end_date=date(2024, 1, 5), initial_capital=10000,
                                       params=_p(stock_trailing_stop_pct=0.25), curve_granularity="day")
    assert r2["stock_exits"] == [] and r2["metrics"]["final_capital"] == pytest.approx(10250.0, abs=0.05)


def test_stock_trailing_stop_no_stop_loss_and_min_gain_activation():
    # 不割肉：A 10 → 12 → 9.6（自高点 −20% 但已跌破成本）→ 10：不触发，继续持有回到 10000
    a = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 12, 12, 12, 12), ("2024-01-04", 9.6, 9.6, 9.6, 9.6),
         ("2024-01-05", 10, 10, 10, 10)]
    b = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 10, 10, 10, 10), ("2024-01-04", 10, 10, 10, 10),
         ("2024-01-05", 10, 10, 10, 10)]
    r = bs.run_best_student_portfolio({"AAA": _bars(a), "BBB": _bars(b)}, start_date=date(2024, 1, 2),
                                      end_date=date(2024, 1, 5), initial_capital=10000,
                                      params=_p(stock_trailing_stop_pct=0.20), curve_granularity="day")
    assert r["stock_exits"] == [] and r["metrics"]["final_capital"] == pytest.approx(10000.0, abs=0.05)
    # 激活门槛：A 10 → 12.5(+25%) → 11.2(−10.4%) → 10.2；D=10%
    a2 = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 12.5, 12.5, 12.5, 12.5), ("2024-01-04", 11.2, 11.2, 11.2, 11.2),
          ("2024-01-05", 10.2, 10.2, 10.2, 10.2)]
    # min_gain=0.2：最高涨幅 25% ≥ 20% → 01-04 触发（11.2 仍 > 10）→ 现金 5600 + 5000 = 10600
    r1 = bs.run_best_student_portfolio({"AAA": _bars(a2), "BBB": _bars(b)}, start_date=date(2024, 1, 2),
                                       end_date=date(2024, 1, 5), initial_capital=10000,
                                       params=_p(stock_trailing_stop_pct=0.10, stock_trailing_min_gain=0.20), curve_granularity="day")
    assert len(r1["stock_exits"]) == 1 and r1["metrics"]["final_capital"] == pytest.approx(10600.0, abs=0.05)
    # min_gain=0.3：最高只涨过 25% < 30% → 不激活 → 一直持有：500×10.2 + 5000 = 10100
    r2 = bs.run_best_student_portfolio({"AAA": _bars(a2), "BBB": _bars(b)}, start_date=date(2024, 1, 2),
                                       end_date=date(2024, 1, 5), initial_capital=10000,
                                       params=_p(stock_trailing_stop_pct=0.10, stock_trailing_min_gain=0.30), curve_granularity="day")
    assert r2["stock_exits"] == [] and r2["metrics"]["final_capital"] == pytest.approx(10100.0, abs=0.05)


def test_periodic_equal_weight_rebalance_trims_winners():
    rows_a = [("2024-01-02", 10, 10, 10, 10), ("2024-03-29", 20, 20, 20, 20), ("2024-04-01", 20, 20, 20, 20)]
    rows_b = [("2024-01-02", 10, 10, 10, 10), ("2024-03-29", 10, 10, 10, 10), ("2024-04-01", 10, 10, 10, 10)]
    r = bs.run_best_student_portfolio({"AAA": _bars(rows_a), "BBB": _bars(rows_b)}, start_date=date(2024, 1, 2),
                                      end_date=date(2024, 4, 1), initial_capital=10000, params=_p(rebalance_per_year=4),
                                      curve_granularity="day")
    assert len(r["rebalances"]) == 1 and r["rebalances"][0]["date"] == "2024-03-29"
    det = {d["stock_code"]: d for d in r["details"]}
    # 初始各 5000 → A 500 股@10、B 500 股@10；03-29 时 A 10000、B 5000（总 15000）→ 各调到 7500：A 375 股、B 750 股
    assert det["AAA"]["end_shares"] == pytest.approx(375.0) and det["BBB"]["end_shares"] == pytest.approx(750.0)
    assert r["metrics"]["final_capital"] == pytest.approx(15000)


def test_industry_cap_initial_weights():
    codes = ["A", "B", "C", "D"]
    valid = np.array([True, True, True, True])
    inds = {"A": "X", "B": "X", "C": "Y", "D": "Z"}
    w = bs.initial_weights(codes, valid, inds, 0.34)
    # 等权时 X 行业占 0.5 > 0.34 → X 封顶 0.34（A、B 各 0.17）；剩下 0.66 由 C、D 均分（各 0.33）
    assert w.tolist() == pytest.approx([0.17, 0.17, 0.33, 0.33])
    # 不设上限 = 等权
    assert bs.initial_weights(codes, valid, inds, None).tolist() == pytest.approx([0.25] * 4)
    # 上限过小（2 个行业，各封顶 0.3 凑不满 1）→ 报错
    with pytest.raises(ValueError, match="过小"):
        bs.initial_weights(["A", "B"], np.array([True, True]), {"A": "X", "B": "Y"}, 0.3)
    # 引擎用行业上限建仓：资金 10000、价格都 10、零费用 → 股数 170/170/330/330
    rows = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 10, 10, 10, 10)]
    r = bs.run_best_student_portfolio({c: _bars(rows) for c in codes}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 3),
                                      initial_capital=10000, params=_p(industry_cap=0.34), industries=inds,
                                      curve_granularity="day")
    sh = {d["stock_code"]: d["end_shares"] for d in r["details"]}
    assert sh == pytest.approx({"A": 170.0, "B": 170.0, "C": 330.0, "D": 330.0})
    assert r["metrics"]["final_capital"] == pytest.approx(10000.0)


def test_exit_rule_param_validation():
    with pytest.raises(ValueError, match="take_profit_pct"):
        bs.validate_params(_p(take_profit_pct=0))
    with pytest.raises(ValueError, match="take_profit_fraction"):
        bs.validate_params(_p(take_profit_fraction=1.5))
    with pytest.raises(ValueError, match="trailing_stop_pct"):
        bs.validate_params(_p(trailing_stop_pct=0.95))
    with pytest.raises(ValueError, match="stock_trailing_stop_pct"):
        bs.validate_params(_p(stock_trailing_stop_pct=0.95))
    with pytest.raises(ValueError, match="rebalance_per_year"):
        bs.validate_params(_p(rebalance_per_year=3))
    p = bs.params_from_mapping({"trailing_stop_pct": "0.25", "stock_trailing_stop_pct": "0.2", "industry_cap": "0.15",
                                "take_profit_pct": None, "rebalance_per_year": "4"})
    assert p.trailing_stop_pct == 0.25 and p.stock_trailing_stop_pct == 0.2 and p.rebalance_per_year == 4
    assert p.take_profit_pct is None


# ── 服务层 / payload / 模板 ────────────────────────────────────────────────
INDEX_ROWS = [("2024-01-02", 1000, 1000, 1000, 1000), ("2024-03-29", 1050, 1050, 1050, 1050),
              ("2024-06-28", 1100, 1100, 1100, 1100), ("2024-07-01", 1120, 1120, 1120, 1120)]


class PathMarket(MarketDataService):
    def __init__(self, stocks):
        self.stocks = stocks

    def fetch_history(self, stock_code, start, end):
        rows = self.stocks.get(stock_code)
        return _bars(rows) if rows is not None else pd.DataFrame()

    def fetch_benchmark_history(self, benchmark_code, start, end):
        return _bars(INDEX_ROWS)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    Base.metadata.create_all(bind=engine)
    try:
        yield session
    finally:
        session.close()


def test_service_best_student_full_result(db):
    svc = BacktestService(PathMarket({"600001": ROWS_A, "600002": ROWS_B}))
    res = svc.run_best_student_backtest(
        db, [{"kind": "stock", "stock_code": "600001", "stock_name": "甲"}, {"kind": "stock", "stock_code": "600002", "stock_name": "乙"}],
        buy_trade_date=date(2024, 1, 2), exit_trade_date=date(2024, 7, 1), initial_capital=10000,
        params={"hold_years": 10, **ZERO}, curve_granularity="day",
    )
    assert res["strategy"] == "best_student" and res["weight_mode"] == "best_student"
    assert res["final_return_pct"] == pytest.approx(60.0, abs=0.01)          # A 10→20、B 20→24
    assert res["benchmark_return_pct"] == pytest.approx(12.0, abs=0.01)      # 1000 → 1120
    assert res["excess_return_pct"] == pytest.approx(res["final_return_pct"] - res["benchmark_return_pct"], abs=0.01)
    assert res["curve"][0]["date"] == "2024-01-02" and res["curve"][-1]["date"] == "2024-07-01"
    det = {d["stock_code"]: d for d in res["details"]}
    assert det["600001"]["buy_trade_date"] == "2024-01-02" and det["600001"]["weight_pct"] == pytest.approx(50.0)
    assert det["600001"]["signal"] == "优等生" and det["600001"]["dividend_received"] == 0.0
    assert res["metrics"]["positions_n"] == 2 and res["reinvests"] == []


def test_service_default_end_date_is_buy_plus_hold_years(db):
    rows_long = ROWS_A + [("2025-01-03", 25, 25, 25, 25), ("2025-12-31", 28, 28, 28, 28), ("2026-01-05", 30, 30, 30, 30)]
    svc = BacktestService(PathMarket({"600001": rows_long}))
    res = svc.run_best_student_backtest(db, [{"kind": "stock", "stock_code": "600001"}], buy_trade_date=date(2024, 1, 2),
                                        exit_trade_date=None, initial_capital=10000, params={"hold_years": 2, **ZERO})
    # 缺省结束日 = 买入日 + 2 年 = 2026-01-02；行情在区间内的最后一天是 2025-12-31（2026-01-05 已超出）
    assert res["buy_trade_date"] == "2024-01-02" and res["exit_trade_date"] == "2025-12-31"
    assert res["eligibility"]["end"] == "2025-12-31"


def test_service_best_student_validation_and_failed_rows(db):
    svc = BacktestService(PathMarket({"600001": ROWS_A}))
    with pytest.raises(ValueError, match="买入日期"):
        svc.run_best_student_backtest(db, [{"kind": "stock", "stock_code": "600001"}], params={**ZERO})
    with pytest.raises(ValueError, match="回测清单为空"):
        svc.run_best_student_backtest(db, [], buy_trade_date=date(2024, 1, 2), params={**ZERO})
    with pytest.raises(ValueError, match="未知的优等生策略参数"):
        svc.run_best_student_backtest(db, [{"kind": "stock", "stock_code": "600001"}], buy_trade_date=date(2024, 1, 2),
                                      params={"dividend_yield": 0.03})
    res = svc.run_best_student_backtest(db, [{"kind": "stock", "stock_code": "600001"}, {"kind": "stock", "stock_code": "999999"}],
                                        buy_trade_date=date(2024, 1, 2), exit_trade_date=date(2024, 7, 1), initial_capital=10000,
                                        params={**ZERO})
    failed = [d for d in res["details"] if d["status"] == "failed"]
    assert len(failed) == 1 and res["eligibility"]["n_failed"] == 1 and res["positions_n"] == 1


def test_payload_dispatch_best_student(db):
    svc = BacktestService(PathMarket({"600001": ROWS_A, "600002": ROWS_B}))
    payload = {"strategy": "best_student", "buy_trade_date": "2024-01-02", "exit_trade_date": "2024-07-01",
               "initial_capital": 10000, "portfolio_line_items": [{"kind": "stock", "stock_code": "600001"},
                                                                    {"kind": "stock", "stock_code": "600002"}],
               "rebalance_per_year": 4, **ZERO}
    res = run_portfolio_backtest_from_payload(db, payload, backtest_service=svc)
    # 季度再平衡：03-29、06-28 各一次（卖强买弱回到等权）→ 10000 → 15000 → 16500（+65%）
    assert res["strategy"] == "best_student" and res["positions_n"] == 2 and len(res["rebalances"]) == 2
    assert res["final_return_pct"] == pytest.approx(65.0, abs=0.01)
    # 嵌套 best_student_params 覆盖平铺参数
    payload2 = dict(payload, best_student_params={"reinvest_target": "cash"})
    res2 = run_portfolio_backtest_from_payload(db, payload2, backtest_service=svc)
    assert res2["best_student_params"]["reinvest_target"] == "cash"
    with pytest.raises(ValueError, match="买入日期"):
        bad = {**payload, "buy_trade_date": None}
        run_portfolio_backtest_from_payload(db, bad, backtest_service=svc)


def test_presets_define_expected_forms():
    ids = [p["id"] for p in BACKTEST_PRESETS]
    assert len(ids) == len(set(ids)) >= 5
    assert {"grid", "best_student"} <= {p["strategy"] for p in BACKTEST_PRESETS}
    gp = get_preset("grid_tp50")
    assert gp["strategy"] == "grid" and gp["params"]["grid_gap"] == 0.05 and gp["params"]["take_profit"] == 0.50
    bp = get_preset("best_student_10y")
    assert bp["strategy"] == "best_student" and bp["params"]["hold_years"] == 10.0
    assert bp["params"]["reinvest_target"] == "all_by_mv" and "dividend_yield" not in bp["params"]
    br = get_preset("best_student_10y_rebal")
    assert br["params"]["rebalance_per_year"] == 4
    # 优等生模板里不再有「假设股息率 / 分红口径」这类临时兼容参数
    assert all("dividend_yield" not in p["params"] and "dividend_mode" not in p["params"]
               for p in BACKTEST_PRESETS if p["strategy"] == "best_student")
    from app.services.grid_strategy import params_from_mapping, validate_params
    from app.services.best_student import params_from_mapping as bs_map, validate_params as bs_validate
    for p in BACKTEST_PRESETS:
        if p["strategy"] == "grid":
            validate_params(params_from_mapping(p["params"]))
        else:
            bs_validate(bs_map(p["params"]))
    assert get_preset("best_student_10y_qfq") is None and get_preset("nope") is None


def test_best_student_curve_granularity_reuses_portfolio_curve():
    days = [d.date() for d in pd.bdate_range("2020-01-01", "2024-12-31")]
    assert portfolio_curve.resolve_granularity(len(days)) == "month"
    res = bs.run_best_student_portfolio({"AAA": _bars(ROWS_A)}, start_date=date(2024, 1, 2), end_date=date(2024, 7, 1),
                                       initial_capital=10000, params=_p(), curve_granularity="auto")
    assert res["curve_granularity"] == "day" and res["curve_points_total"] == 4
