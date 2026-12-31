# -*- coding: utf-8 -*-
"""分红口径：前复权→不复权还原、红利税、实际分红模式（按市值再投 / 送转 / 留现金）、口径切换。全部离线。"""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from app.services import best_student as bs
from app.services import dividends as dv

ZERO = dict(commission_rate=0.0, commission_min=0.0, transfer_rate=0.0, slippage=0.0, stamp_old=0.0, stamp_new=0.0)


def _bars(rows):
    return pd.DataFrame({
        "日期": pd.to_datetime([r[0] for r in rows]),
        "开盘": [r[1] for r in rows], "最高": [r[2] for r in rows],
        "最低": [r[3] for r in rows], "收盘": [r[4] for r in rows], "成交量": 1.0,
    })


def _ev(rows):
    return pd.DataFrame({"ex_date": pd.to_datetime([r[0] for r in rows]),
                         "cash_per_share": [r[1] for r in rows], "bonus_per_share": [r[2] for r in rows]})


# ── 纯函数：税 / 还原 / 对账 ────────────────────────────────────────────────
def test_dividend_tax_rate_brackets():
    assert dv.dividend_tax_rate(1) == 0.20 and dv.dividend_tax_rate(30) == 0.20
    assert dv.dividend_tax_rate(31) == 0.10 and dv.dividend_tax_rate(365) == 0.10
    assert dv.dividend_tax_rate(366) == 0.0 and dv.dividend_tax_rate(3650) == 0.0


def test_reconstruct_raw_single_cash_event():
    # 前复权 [9.5, 9.5, 9.5] 对应不复权 [10, 10, 9.5]，第 3 天除息 0.5 元（k=1-0.5/10=0.95）
    q = pd.Series([9.5, 9.5, 9.5], index=pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"]))
    ev = _ev([("2024-01-04", 0.5, 0.0)])
    raw = dv.reconstruct_raw(q, ev, anchor="2024-01-04")
    assert raw.tolist() == pytest.approx([10.0, 10.0, 9.5])


def test_reconstruct_raw_bonus_only_and_no_events():
    # 10 送 10（每股送 1 股）：k=1/(1+1)=0.5；前复权 9.0909 → 不复权 18.18…；除权日当天不变
    q = pd.Series([9.090909, 9.090909], index=pd.to_datetime(["2024-01-02", "2024-01-03"]))
    ev = _ev([("2024-01-03", 0.0, 1.0)])
    raw = dv.reconstruct_raw(q, ev, anchor="2024-01-03")
    assert raw.iloc[0] == pytest.approx(18.1818, abs=1e-3) and raw.iloc[1] == pytest.approx(9.0909, abs=1e-3)
    # 无事件原样返回；除权日早于首日不调整
    assert dv.reconstruct_raw(q, None).tolist() == pytest.approx(q.tolist())
    ev_old = _ev([("2023-12-29", 1.0, 0.0)])
    assert dv.reconstruct_raw(q, ev_old, anchor="2024-01-03").tolist() == pytest.approx(q.tolist())


def test_reconstruct_excludes_events_after_anchor():
    q = pd.Series([10.0, 10.0], index=pd.to_datetime(["2024-01-02", "2024-01-03"]))
    ev = _ev([("2024-06-01", 1.0, 0.0)])          # 基准日之后的除息：前复权价里还没反映，不能还原
    assert dv.reconstruct_raw(q, ev, anchor="2024-01-03").tolist() == pytest.approx([10.0, 10.0])
    # 基准日在除息之后（传的是截取片段）：要还原
    raw = dv.reconstruct_raw(q, ev, anchor="2024-12-31")
    assert raw.iloc[0] == pytest.approx(11.0) and raw.iloc[1] == pytest.approx(11.0)


def test_verify_reconstruction_detects_tiny_and_bonus_consistency():
    q = pd.Series([9.5, 9.5, 9.5], index=pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"]))
    ev = _ev([("2024-01-04", 0.5, 0.0)])
    raw = dv.reconstruct_raw(q, ev, anchor="2024-01-04")
    chk = dv.verify_reconstruction(q, raw, ev, anchor="2024-01-04")
    # 前复权 +0.0%；不复权 + 除息日收盘再投：0.5/9.5 ≈ +5.26% 但价格 10→9.5 亏 5% → 约 -0.25pp 的差异量级（再投价与除权参考价的差）
    assert chk["qfq_total"] == pytest.approx(0.0, abs=1e-9)
    assert chk["drip_total"] == pytest.approx((9.5 + 0.5) / 10.0 - 1, abs=1e-9)
    assert 0 <= chk["diff_pp"] < 1.0
    # 送转：前复权收益为 0，不复权+送股也应为 0
    q2 = pd.Series([9.090909, 9.090909], index=pd.to_datetime(["2024-01-02", "2024-01-03"]))
    ev2 = _ev([("2024-01-03", 0.0, 1.0)])
    raw2 = dv.reconstruct_raw(q2, ev2, anchor="2024-01-03")
    chk2 = dv.verify_reconstruction(q2, raw2, ev2, anchor="2024-01-03")
    assert chk2["drip_total"] == pytest.approx(0.0, abs=1e-4) and chk2["diff_pp"] < 0.01


def test_events_by_code_groups_and_empty():
    ev = pd.DataFrame({"code": ["600519", "000651", "600519"], "ex_date": pd.to_datetime(["2024-01-01", "2024-02-01", "2023-06-01"]),
                       "cash_per_share": [1.0, 2.0, 0.5], "bonus_per_share": [0.0, 0.0, 0.0]})
    m = dv.events_by_code(ev, ["600519", "999999"])
    assert list(m["600519"]["ex_date"].dt.strftime("%Y-%m-%d")) == ["2023-06-01", "2024-01-01"]   # 按日期升序
    assert "000651" not in m and len(m["999999"]) == 0
    assert dv.events_by_code(None, ["600519"])["600519"].empty


# ── 引擎 actual 模式 ────────────────────────────────────────────────────────
def _run_actual(bars_map, events_map, target="all_by_mv", extra_end=None):
    p = bs.BestStudentParams(hold_years=10.0, reinvest_target=target, **ZERO)
    end = extra_end or max(pd.Timestamp(b["日期"].iloc[-1]).date() for b in bars_map.values())
    start = min(pd.Timestamp(b["日期"].iloc[0]).date() for b in bars_map.values())
    return bs.run_best_student_portfolio(bars_map, start_date=start, end_date=end, initial_capital=10000, params=p,
                                         dividend_events=events_map, qfq_anchor=pd.to_datetime(end), curve_granularity="day")


def test_actual_mode_cash_dividend_taxed_and_reinvested_by_market_value():
    # A：前复权恒 9.5（=不复权 10,10,9.5，第 3 天除息 0.5）；B：恒 10（无分红）
    a = [("2024-01-02", 9.5, 9.5, 9.5, 9.5), ("2024-01-03", 9.5, 9.5, 9.5, 9.5), ("2024-01-04", 9.5, 9.5, 9.5, 9.5)]
    b = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 10, 10, 10, 10), ("2024-01-04", 10, 10, 10, 10)]
    ev = {"AAA": _ev([("2024-01-04", 0.5, 0.0)])}
    res = _run_actual({"AAA": _bars(a), "BBB": _bars(b)}, ev)
    m = res["metrics"]
    # 引擎用不复权价建仓：A 5000/10=500 股、B 500 股；第 3 天 A 除息 0.5（持有 2 天 → 税 20%）
    sh_a, sh_b = 500.0, 500.0
    gross = sh_a * 0.5
    net = gross * 0.8
    # 除息后 A 市值 500×9.5=4750、B 5000（总 9750）→ 分红按市值占比再买：A 得 4750/9750、B 得 5000/9750，按当日不复权价买入
    w_a = 4750 / 9750
    end_a = sh_a + (net * w_a) / 9.5
    end_b = sh_b + (net * (1 - w_a)) / 10
    final = end_a * 9.5 + end_b * 10
    assert final == pytest.approx(9750 + net, abs=0.05)        # 价格跌 250、税后分红 200 → 净 −50
    assert m["dividend_gross_total"] == pytest.approx(gross, abs=0.01)
    assert m["dividend_tax_total"] == pytest.approx(gross * 0.2, abs=0.01)
    assert m["dividend_total"] == pytest.approx(net, abs=0.01)
    assert m["final_capital"] == pytest.approx(final, abs=0.05)
    assert m["final_return_pct"] == pytest.approx((final / 10000 - 1) * 100, abs=0.01)
    det = {d["stock_code"]: d for d in res["details"]}
    assert det["AAA"]["end_shares"] == pytest.approx(end_a, rel=1e-4) and det["BBB"]["end_shares"] == pytest.approx(end_b, rel=1e-4)
    assert det["AAA"]["dividend_received"] == pytest.approx(net * w_a, abs=0.01)
    assert det["BBB"]["dividend_received"] == pytest.approx(net * (1 - w_a), abs=0.01)   # 按市值分到，不是只给派息的股票


def test_actual_mode_cash_target_and_same_stock_target():
    a = [("2024-01-02", 9.5, 9.5, 9.5, 9.5), ("2024-01-03", 9.5, 9.5, 9.5, 9.5), ("2024-01-04", 9.5, 9.5, 9.5, 9.5)]
    b = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 10, 10, 10, 10), ("2024-01-04", 10, 10, 10, 10)]
    ev = {"AAA": _ev([("2024-01-04", 0.5, 0.0)])}
    r_cash = _run_actual({"AAA": _bars(a), "BBB": _bars(b)}, ev, target="cash")
    sh_a, net = 500.0, 500.0 * 0.5 * 0.8
    assert r_cash["details"][0]["end_shares"] == pytest.approx(sh_a)   # 留现金：股数不变
    assert r_cash["metrics"]["final_capital"] == pytest.approx(sh_a * 9.5 + 500 * 10 + net, abs=0.05)   # 9750 + 200
    # 再买本股：A 把 net 全买自己 → A 股数增加 net/9.5
    r_same = _run_actual({"AAA": _bars(a), "BBB": _bars(b)}, ev, target="same_stock")
    det = {d["stock_code"]: d for d in r_same["details"]}
    assert det["AAA"]["end_shares"] == pytest.approx(sh_a + net / 9.5, rel=1e-4) and det["BBB"]["end_shares"] == pytest.approx(500.0)
    assert r_same["metrics"]["final_capital"] == pytest.approx(9750 + net, abs=0.05)


def test_actual_mode_bonus_shares_no_cash():
    # A：10 送 1（前复权恒 9.0909、不复权 10 → 除权日 9.0909），无现金分红；B 恒 10
    a = [("2024-01-02", 9.090909, 9.090909, 9.090909, 9.090909), ("2024-01-03", 9.090909, 9.090909, 9.090909, 9.090909)]
    b = [("2024-01-02", 10, 10, 10, 10), ("2024-01-03", 10, 10, 10, 10)]
    ev = {"AAA": _ev([("2024-01-03", 0.0, 0.1)])}       # 每股送 0.1 股
    res = _run_actual({"AAA": _bars(a), "BBB": _bars(b)}, ev)
    # 不复权 10 元建仓 500 股；10 送 1 → 550 股 × 9.0909 = 5000（送转不是收益，只是拆细）；B 5000 → 总 10000
    assert res["details"][0]["end_shares"] == pytest.approx(550.0, rel=1e-4)
    assert res["metrics"]["final_capital"] == pytest.approx(10000.0, abs=0.05)
    assert res["metrics"]["dividend_total"] == 0.0


def test_no_events_means_no_dividends_and_validation():
    rows = [("2024-01-02", 10, 10, 10, 10), ("2024-06-28", 12, 12, 12, 12), ("2024-07-01", 11, 11, 11, 11)]
    r = bs.run_best_student_portfolio({"AAA": _bars(rows)}, start_date=date(2024, 1, 2), end_date=date(2024, 7, 1),
                                      initial_capital=10000, params=bs.BestStudentParams(**ZERO), curve_granularity="day")
    assert r["metrics"]["dividend_total"] == 0.0 and r["reinvests"] == []
    assert r["metrics"]["final_capital"] == pytest.approx(11000)      # 没有事件 = 不分红，只有价格 10 → 11
    with pytest.raises(ValueError, match="reinvest_target"):
        bs.validate_params(bs.BestStudentParams(reinvest_target="magic"))
    with pytest.raises(ValueError, match="stock_trailing_stop_pct"):
        bs.validate_params(bs.BestStudentParams(stock_trailing_stop_pct=0))
    with pytest.raises(ValueError, match="未知的优等生策略参数"):
        bs.params_from_mapping({"dividend_mode": "actual"})      # 旧临时参数已删除


def test_presets_best_student_actual_only():
    from app.services.backtest_presets import get_preset, BACKTEST_PRESETS
    from app.services.best_student import params_from_mapping, validate_params

    p10 = get_preset("best_student_10y")["params"]
    assert p10["reinvest_target"] == "all_by_mv" and "dividend_yield" not in p10
    validate_params(params_from_mapping(p10))
    br = get_preset("best_student_10y_rebal")["params"]
    assert br["rebalance_per_year"] == 4
    validate_params(params_from_mapping(br))
    assert all("dividend_yield" not in p["params"] and "dividend_mode" not in p["params"]
               for p in BACKTEST_PRESETS if p["strategy"] == "best_student")
    assert get_preset("best_student_10y_qfq") is None and get_preset("best_student_10y_div5") is None
