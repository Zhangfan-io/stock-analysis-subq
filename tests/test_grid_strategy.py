# -*- coding: utf-8 -*-
"""网格 + 倍投 + 目标止盈（永不割肉）纯函数引擎：手算场景对拍。全部离线。"""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from app.services import grid_strategy as gs

ZERO_FEES = dict(commission_rate=0.0, commission_min=0.0, transfer_rate=0.0, stamp_old=0.0, stamp_new=0.0, slippage=0.0)


def _bars(rows):
    return pd.DataFrame({
        "日期": pd.to_datetime([r[0] for r in rows]),
        "开盘": [r[1] for r in rows], "最高": [r[2] for r in rows],
        "最低": [r[3] for r in rows], "收盘": [r[4] for r in rows], "成交量": 1.0,
    })


def _p(**kw):
    base = dict(grid_gap=0.10, grid_levels=3, mult=2.0, single_cap=0.05, init_exposure=0.05, max_exposure=1.0,
                take_profit=0.50, after_exit="retire", lot=1, **ZERO_FEES)
    base.update(kw)
    return gs.GridParams(**base)


# 单手算场景：10 →（跌到 9.0 买第 2 层）→（跌到 8.1 买第 3 层）→ 涨到 12.9 触发浮盈 50% 止盈
BARS = [
    ("2024-01-02", 10.0, 10.2, 9.90, 10.0),
    ("2024-01-03", 9.20, 9.30, 8.95, 9.10),
    ("2024-01-04", 8.20, 8.30, 8.05, 8.20),
    ("2024-01-05", 12.5, 12.9, 12.4, 12.7),
    ("2024-01-08", 12.0, 12.2, 11.9, 12.0),
]


def _run(bars=BARS, code="AAA", **kw):
    p = _p(**kw)
    return gs.run_grid_portfolio({code: _bars(bars)}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 8),
                                 initial_capital=kw.pop("capital", 70000) if "capital" in kw else 70000,
                                 params=p, names={code: "测试"}, curve_granularity="day")


# ── 参数校验 ──────────────────────────────────────────────────────────────
def test_params_validation_and_mapping():
    with pytest.raises(ValueError, match="grid_gap"):
        gs.validate_params(_p(grid_gap=0))
    with pytest.raises(ValueError, match="grid_levels"):
        gs.validate_params(_p(grid_levels=0))
    with pytest.raises(ValueError, match="mult"):
        gs.validate_params(_p(mult=0.5))
    with pytest.raises(ValueError, match="single_cap"):
        gs.validate_params(_p(single_cap=0))
    with pytest.raises(ValueError, match="max_exposure"):
        gs.validate_params(_p(init_exposure=0.5, max_exposure=0.3))
    with pytest.raises(ValueError, match="take_profit"):
        gs.validate_params(_p(take_profit=0))
    with pytest.raises(ValueError, match="after_exit"):
        gs.validate_params(_p(after_exit="hold"))

    p = gs.params_from_mapping({"grid_gap": "0.08", "grid_levels": "2", "take_profit": None, "allow_partial_fill": "false"})
    assert p.grid_gap == 0.08 and p.grid_levels == 2 and p.take_profit is None and p.allow_partial_fill is False
    assert gs.params_from_mapping(None) == gs.GridParams()
    with pytest.raises(ValueError, match="未知的网格策略参数"):
        gs.params_from_mapping({"grid_gap": 0.05, "grid_gp": 0.08})
    with pytest.raises(ValueError, match="无法解析"):
        gs.params_from_mapping({"grid_gap": "abc"})


# ── 基准手算场景 ──────────────────────────────────────────────────────────
def test_martingale_levels_and_target_take_profit():
    res = _run()
    trades = res["trades"]
    buys = [t for t in trades if t["side"] == "buy"]
    sells = [t for t in trades if t["side"] == "sell"]
    # 第 1 层 500/10=50 股；第 2 层 1000/9=111 股；第 3 层 2000/8.1=246 股（向下取整）
    assert [b["level"] for b in buys] == [1, 2, 3]
    assert [b["price"] for b in buys] == [pytest.approx(10.0), pytest.approx(9.0), pytest.approx(8.1)]
    assert [b["shares"] for b in buys] == [50, 111, 246]
    assert [b["date"] for b in buys] == ["2024-01-02", "2024-01-03", "2024-01-04"]
    # 整体止盈：均价 3491.6/407=8.5789，目标 12.8683；当日最高 12.9 >= 目标 → 整笔卖出 407 股
    assert len(sells) == 1
    s = sells[0]
    assert s["reason"] == "take_profit" and s["shares"] == 407 and s["date"] == "2024-01-05"
    assert s["price"] == pytest.approx(8.5789 * 1.5, abs=1e-3)
    assert s["return_pct"] == pytest.approx(50.0, abs=0.05)
    ex = res["exits"][0]
    assert ex["levels_used"] == 3 and ex["hold_days"] == 3 and ex["return_pct"] == pytest.approx(50.0, abs=0.05)
    m = res["metrics"]
    assert m["n_buy_trades"] == 3 and m["n_exits"] == 1 and m["positions_n"] == 1 and m["win_rate_pct"] == 100.0
    assert m["final_capital"] == pytest.approx(70000 + 1745.8, abs=0.05)
    # 单股上限：成本 3491.6 <= 5% * 70000 = 3500
    assert m["max_single_cost_pct"] == pytest.approx(3491.6 / 70000 * 100, abs=0.01)
    assert m["max_single_cost_pct"] <= 5.0
    d = res["details"][0]
    assert d["status"] == "completed" and d["first_buy_date"] == "2024-01-02" and d["max_levels"] == 3
    assert d["realized_pnl"] == pytest.approx(1745.8, abs=0.05) and d["unrealized_pnl"] == 0.0
    assert d["n_buys"] == 3 and d["n_exits"] == 1 and d["end_shares"] == 0
    # after_exit=retire：止盈后价格回落也不再买
    assert [t for t in trades if t["date"] > "2024-01-05"] == []
    assert res["daily"][-1]["equity"] == pytest.approx(71745.8, abs=0.05)
    assert res["daily"][-1]["n_holdings"] == 0


def test_never_sell_underwater_or_below_take_profit():
    rows = [
        ("2024-01-02", 10.0, 10.2, 9.90, 10.0),
        ("2024-01-03", 9.20, 9.30, 8.95, 9.10),
        ("2024-01-04", 8.20, 8.30, 8.05, 8.20),
        ("2024-01-05", 11.5, 12.8, 11.4, 12.5),   # 最高 12.8 < 止盈目标 12.8683 → 不卖
        ("2024-01-08", 7.50, 7.80, 6.90, 7.00),   # 被套 → 不卖
    ]
    res = _run(bars=rows)
    assert res["exits"] == [] and res["metrics"]["n_exits"] == 0
    assert all(t["side"] == "buy" for t in res["trades"])
    d = res["details"][0]
    assert d["end_shares"] == 407 and d["realized_pnl"] == 0.0
    assert d["unrealized_pnl"] == pytest.approx(407 * 7.0 - 3491.6, abs=0.05)
    assert res["metrics"]["realized_pnl"] == 0.0 and res["metrics"]["unrealized_pnl"] < 0
    assert res["daily"][-1]["equity"] == pytest.approx(70000 - 3491.6 + 407 * 7.0, abs=0.05)


def test_take_profit_none_means_never_sell_even_if_price_triples():
    rows = [("2024-01-02", 10.0, 10.2, 9.90, 10.0), ("2024-01-03", 25.0, 30.0, 24.0, 28.0)]
    p = _p(take_profit=None)
    res = gs.run_grid_portfolio({"AAA": _bars(rows)}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 3),
                                initial_capital=70000, params=p, curve_granularity="day")
    assert res["exits"] == [] and res["metrics"]["n_exits"] == 0
    assert res["details"][0]["end_shares"] == 50
    assert res["metrics"]["final_capital"] == pytest.approx(70000 - 500 + 50 * 28.0, abs=0.05)


def test_t_plus_one_no_same_day_sell_after_buy():
    rows = [
        ("2024-01-02", 10.0, 10.2, 9.90, 10.0),    # 首层 50 股 @10，目标 15.0
        ("2024-01-03", 9.20, 14.0, 8.95, 13.9),    # 先按 9.0 买 111 股；当日最高 14.0 < 旧目标 15.0 → 不卖
        ("2024-01-04", 13.9, 14.2, 13.8, 14.0),    # 新均价 9.3106 目标 13.9659，最高 14.2 -> 卖 161 股
        ("2024-01-05", 14.0, 14.1, 13.9, 14.0),
    ]
    res = _run(bars=rows)
    sells = [t for t in res["trades"] if t["side"] == "sell"]
    assert len(sells) == 1 and sells[0]["date"] == "2024-01-04" and sells[0]["shares"] == 161
    assert res["exits"][0]["levels_used"] == 2 and res["exits"][0]["hold_days"] == 2
    # 当日买入的新股没有被当日卖出：01-03 只有买单
    assert all(t["side"] == "buy" for t in res["trades"] if t["date"] == "2024-01-03")


def test_reenter_uses_exit_price_as_new_anchor():
    res = _run(after_exit="reenter")
    after = [t for t in res["trades"] if t["date"] == "2024-01-08"]
    assert len(after) == 1 and after[0]["side"] == "buy" and after[0]["reason"] == "grid" and after[0]["level"] == 1
    exit_px = res["exits"][0]["exit_price"]
    assert after[0]["price"] == pytest.approx(exit_px)
    assert after[0]["shares"] == 38                      # floor(500 / 12.8683) = 38
    # 止盈当日不会立刻再买
    assert all(t["side"] == "sell" for t in res["trades"] if t["date"] == "2024-01-05")


def test_real_fees_reduce_take_profit_below_threshold():
    p = gs.GridParams(grid_gap=0.10, grid_levels=1, mult=2.0, single_cap=0.05, init_exposure=1.0, max_exposure=1.0,
                      take_profit=0.50, after_exit="retire", lot=1, slippage=0.001)
    rows = [("2024-01-02", 10.0, 10.1, 9.9, 10.0), ("2024-01-03", 16.0, 16.5, 15.8, 16.0)]
    res = gs.run_grid_portfolio({"AAA": _bars(rows)}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 3),
                                initial_capital=10000, params=p, curve_granularity="day")
    ex = res["exits"][0]
    # 止盈触发价 = 含费均价 * 1.5；成交价再扣 0.1% 滑点；最低 5 元佣金 + 印花税让到手收益低于 50%
    assert ex["exit_price"] == pytest.approx(ex["avg_cost"] * 1.5 * (1 - 0.001), abs=0.005)
    assert ex["avg_cost"] > 10.0                      # 含买入费用，均价高于成交价
    assert 45.0 < ex["return_pct"] < 50.0
    assert res["metrics"]["fees_total"] > 0


def test_high_price_stock_cannot_afford_one_lot():
    rows = [("2024-01-02", 900.0, 901.0, 899.0, 900.0), ("2024-01-03", 901.0, 902.0, 900.0, 901.0)]
    res = gs.run_grid_portfolio({"AAA": _bars(rows)}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 3),
                                initial_capital=70000, params=_p(lot=100), curve_granularity="day")
    assert res["trades"] == [] and res["metrics"]["positions_n"] == 0
    assert res["details"][0]["status"] == "untriggered"
    assert res["metrics"]["final_capital"] == pytest.approx(70000)


def test_priority_deeper_level_first_then_score_and_cash_reserve():
    # 2 只股票、K=3、总仓位上限 75%：第 2 天同时触发多笔买单，现金不足
    pa = [("2024-01-02", 10.0, 10.1, 9.9, 10.0), ("2024-01-03", 9.0, 9.1, 8.8, 8.9), ("2024-01-04", 8.9, 9.0, 8.8, 8.95)]
    pb = [("2024-01-02", 10.0, 10.1, 9.9, 10.0), ("2024-01-03", 8.5, 8.6, 7.9, 8.0), ("2024-01-04", 8.0, 8.1, 7.9, 8.0)]
    p = _p(grid_levels=3, single_cap=0.6, init_exposure=0.75, max_exposure=0.75, allow_partial_fill=False)
    res = gs.run_grid_portfolio({"AAA": _bars(pa), "BBB": _bars(pb)}, start_date=date(2024, 1, 2),
                                end_date=date(2024, 1, 4), initial_capital=70000, params=p,
                                scores={"AAA": 9.0, "BBB": 1.0}, curve_granularity="day")
    day1 = [t for t in res["trades"] if t["date"] == "2024-01-03"]
    # 深度优先：BBB 的第 3 层（最深）先成交；然后同层按评分：AAA 第 2 层先于 BBB 第 2 层
    assert day1[0]["code"] == "BBB" and day1[0]["level"] == 3
    assert day1[1]["code"] == "AAA" and day1[1]["level"] == 2
    assert not any(t["code"] == "BBB" and t["level"] == 2 for t in day1)   # 现金不够整笔 → 跳过
    assert all(t["date"] == "2024-01-03" for t in day1)
    assert res["daily"][-1]["exposure"] if "exposure" in res["daily"][-1] else True
    # 每日仓位从未超过总仓位上限
    assert max(d["exposure"] for d in res["daily"]) <= 0.75 + 1e-9
    assert res["metrics"]["max_single_cost_pct"] <= 60.0


def test_partial_fill_uses_leftover_cash_in_whole_lots():
    pa = [("2024-01-02", 10.0, 10.1, 9.9, 10.0), ("2024-01-03", 9.0, 9.1, 8.8, 8.9), ("2024-01-04", 8.9, 9.0, 8.8, 8.95)]
    pb = [("2024-01-02", 20.0, 20.1, 19.9, 20.0), ("2024-01-03", 17.8, 18.5, 17.6, 18.0), ("2024-01-04", 18.0, 18.1, 17.9, 18.0)]
    p = _p(grid_gap=0.10, grid_levels=2, mult=2.0, single_cap=0.6, init_exposure=0.5, max_exposure=1.0,
           allow_partial_fill=True, lot=1)
    res = gs.run_grid_portfolio({"AAA": _bars(pa), "BBB": _bars(pb)}, start_date=date(2024, 1, 2),
                                end_date=date(2024, 1, 3), initial_capital=10000, params=p,
                                scores={"AAA": 1.0, "BBB": 9.0}, curve_granularity="day")
    day1 = [t for t in res["trades"] if t["date"] == "2024-01-03"]
    # unit=min(0.6/3, 0.5/2)*10000=2000：初始 A 200 股@10 + B 100 股@20 = 4000，现金 6000；
    # 第 2 天第 2 层各需 4000：B（评分高）先整笔成交 222 股@18=3996，剩 2004 → A 部分成交 222 股@9=1998，剩 6 元
    assert day1[0]["code"] == "BBB" and day1[0]["shares"] == 222 and day1[0]["partial"] is False
    assert day1[1]["code"] == "AAA" and day1[1]["shares"] == 222 and day1[1]["partial"] is True
    assert res["daily"][-1]["cash"] == pytest.approx(6.0, abs=1e-6)
    assert res["metrics"]["min_cash_pct"] >= 0.0
    assert all(d["cash"] >= -1e-6 for d in res["daily"])


def test_cap_is_never_exceeded_with_lots_and_multiple_levels():
    rows = [("2024-01-02", 10.0, 10.1, 9.9, 10.0), ("2024-01-03", 8.9, 9.0, 8.9, 9.0),
            ("2024-01-04", 8.0, 8.1, 8.0, 8.1), ("2024-01-05", 7.2, 7.3, 7.2, 7.3)]
    res = gs.run_grid_portfolio({"AAA": _bars(rows)}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 5),
                                initial_capital=70000, params=_p(grid_gap=0.10, grid_levels=3, lot=100, mult=2.0, single_cap=0.05, init_exposure=0.05),
                                curve_granularity="day")
    assert res["metrics"]["max_single_cost_pct"] <= 5.0 + 1e-9
    assert res["metrics"]["max_single_weight_pct"] <= 5.0 + 1e-9
    # 每一层都是 100 股整数倍
    assert all(t["shares"] % 100 == 0 for t in res["trades"])


def test_empty_inputs_and_cancel():
    p = _p()
    res = gs.run_grid_portfolio({}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 8), initial_capital=70000, params=p)
    assert res["metrics"]["error"] == "无可用行情" and res["curve"] == []
    res2 = gs.run_grid_portfolio({"AAA": _bars(BARS)}, start_date=date(2025, 1, 1), end_date=date(2025, 2, 1),
                                 initial_capital=70000, params=p)
    assert res2["metrics"]["error"] == "无可用行情"
    res3 = gs.run_grid_portfolio({"AAA": _bars(BARS)}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 8),
                                 initial_capital=70000, params=p, cancel_requested=lambda: True)
    assert res3["cancelled"] is True
    with pytest.raises(ValueError, match="initial_capital"):
        gs.run_grid_portfolio({"AAA": _bars(BARS)}, start_date=date(2024, 1, 2), end_date=date(2024, 1, 8),
                              initial_capital=0, params=p)


def test_curve_sampling_keeps_first_last_and_exit_dates():
    res = _run()
    dates = [p["date"] for p in res["curve"]]
    assert dates[0] == "2024-01-02" and dates[-1] == "2024-01-08"
    assert "2024-01-05" in dates                 # 止盈日必须保留在抽稀曲线上
    assert res["curve_granularity"] == "day" and res["curve_points_total"] == 5
