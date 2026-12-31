# -*- coding: utf-8 -*-
"""确定性持仓提醒：再平衡日动作清单 / 单票权重超限 / 除权除息；政策与逻辑档案；幂等与去重。全部离线。"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.services import alerts as al
from app.services.alerts import AlertService, build_rebalance_plan, evaluate_alerts, target_weights

PROJECT_ROOT = Path(__file__).resolve().parents[1]

POLICY = {
    "stock_target": 0.70, "bond_target": 0.30, "single_stock_cap": 0.10,
    "single_stock_cap_multiple": 2.0, "rebalance_rule": "quarterly_last_trading_day",
    "ex_dividend_lookahead_days": 14,
}


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    Base.metadata.create_all(bind=engine)
    try:
        yield session
    finally:
        session.close()


def _item(code, name, mv, price=10.0, shares=1000.0, asset_class="stock", currency="CNY"):
    return {"code": code, "name": name, "asset_class": asset_class, "currency": currency, "price": price,
            "shares": shares, "market_value": mv, "market_value_cny": mv}


def _snap(items, cash=0.0, fx=0.85):
    total = sum(float(i["market_value_cny"]) for i in items) + cash
    by_class: dict[str, float] = {}
    for i in items:
        by_class[i["asset_class"]] = by_class.get(i["asset_class"], 0.0) + float(i["market_value_cny"])
        i["weight_pct"] = round(float(i["market_value_cny"]) / total * 100.0, 2) if total > 0 else None
    return {"items": items,
            "summary": {"total_assets": total, "market_value": total - cash, "cash": cash, "by_class": by_class},
            "account": {"cash": cash}, "fx": {"HKDCNY": fx, "source": "测试"}}


# ── 纯函数：日历 / 目标权重 / 再平衡清单 ────────────────────────────────────────

def test_quarter_calendar_helpers():
    cal = [date(2026, 9, 30), date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 4), date(2027, 3, 31)]
    assert al.quarter_label(date(2026, 12, 30)) == "2026Q4"
    # 用交易日历：本季度最后一个交易日（不是自然日 12-31 的近似）
    cal2 = [date(2026, 12, 29), date(2026, 12, 30)]
    assert al.quarter_last_trading_day(date(2026, 12, 30), cal2) == date(2026, 12, 30)
    # 没日历：退回最后一个工作日（2022-12-31 是周六 → 2022-12-30 周五）
    assert al.quarter_last_trading_day(date(2022, 12, 1), []) == date(2022, 12, 30)
    assert al.next_rebalance_date(date(2026, 12, 30), cal) == date(2026, 12, 31)
    assert al.next_rebalance_date(date(2026, 12, 31), cal) == date(2026, 12, 31)
    # 本季度已过 → 下一季度
    assert al.next_rebalance_date(date(2027, 1, 5), cal) == date(2027, 3, 31)


def test_target_weights_equal_cap_and_explicit():
    stocks = [_item("A", "甲", 25000), _item("B", "乙", 25000), _item("C", "丙", 25000), _item("D", "丁", 25000)]
    # 口径 B（multiple=2.0）：有效上限 = max(10%, 2×17.5%) = 35% → 目标 = min(17.5%, 35%) = 17.5%，4 只合计 70%
    w = target_weights(stocks, POLICY, {})
    for c in "ABCD":
        assert w[c]["raw"] == pytest.approx(0.175)        # 70% / 4 等权
        assert w[c]["target"] == pytest.approx(0.175)     # 目标=raw；35% 只是报警线
    assert sum(x["target"] for x in w.values()) == pytest.approx(0.70)
    # 口径 A（硬上限）：把 multiple 设 0 → 有效上限 = 10% → 目标 10%，4 只合计 40%
    w_hard = target_weights(stocks, {**POLICY, "single_stock_cap_multiple": 0.0}, {})
    for c in "ABCD":
        assert w_hard[c]["target"] == pytest.approx(0.10)
    assert sum(x["target"] for x in w_hard.values()) == pytest.approx(0.40)
    # 逻辑档案里单独设目标权重：A 20%，剩余 50% 由 B/C/D 均分；上限放到 25% 看原始值
    pol = {**POLICY, "single_stock_cap": 0.25}
    w2 = target_weights(stocks, pol, {"A": {"target_weight": 0.20}})
    assert w2["A"]["target"] == pytest.approx(0.20)
    assert w2["B"]["target"] == pytest.approx((0.70 - 0.20) / 3)
    # 空列表 / 0 只
    assert target_weights([], POLICY, {}) == {}


def test_build_rebalance_plan_amounts_shares_cap_and_notes():
    items = [_item("601318", "中国平安", 60000, price=50.0), _item("601601", "中国太保", 20000, price=20.0),
             _item("02601.HK", "中国太保H", 15000, price=30.0, currency="HKD"), _item("02628.HK", "中国人寿H", 5000, price=20.0, currency="HKD")]
    snap = _snap(items, cash=0.0, fx=0.85)
    snap["summary"]["total_assets"] = 100000.0
    plan = build_rebalance_plan(snap, POLICY, {})
    rows = {r["code"]: r for r in plan["rows"]}
    assert plan["total_assets_cny"] == 100000.0
    # 口径 B（默认 multiple=2.0）：4 只等权 70%/4=17.5%，有效上限 max(10%,35%)=35% → 目标 17.5%，合计 70%
    assert plan["capped_stock_target_pct"] == pytest.approx(70.0)
    for c, target in [("601318", 17500.0), ("601601", 17500.0), ("02601.HK", 17500.0), ("02628.HK", 17500.0)]:
        assert rows[c]["target_value_cny"] == pytest.approx(target)
        assert rows[c]["target_weight_pct"] == pytest.approx(17.5)
    # 平安 60000 → 17500：卖 42500 元；价格 50 元 → 100 股整数倍向下取整 = 800 股
    assert rows["601318"]["action"] == "卖出" and rows["601318"]["delta_cny"] == pytest.approx(-42500.0)
    assert rows["601318"]["order_shares"] == 800 and rows["601318"]["order_note"] == "100 股整数倍"
    assert rows["601601"]["action"] == "卖出" and rows["601601"]["delta_cny"] == pytest.approx(-2500.0)
    assert rows["601601"]["order_shares"] == 100
    # 港股：02601 每手 200 股，差额 2500 元 ≈ 98 股 → 不足一手，不操作
    assert rows["02601.HK"]["delta_cny"] == pytest.approx(2500.0)
    assert rows["02601.HK"]["order_shares"] == 0 and rows["02601.HK"]["action"] == "不足一手"
    assert "每手 200 股" in rows["02601.HK"]["order_note"]
    # 02628 每手 1000 股，差额 12500 元 ≈ 735 股 → 不足一手（1 手≈¥17000），不操作
    assert rows["02628.HK"]["order_shares"] == 0 and rows["02628.HK"]["action"] == "不足一手"
    assert "每手 1000 股" in rows["02628.HK"]["order_note"]
    # 债券/现金：目标 = 100000 − 4×17500 = 30000；当前 0 → 买入 30000
    ns = plan["non_stock"]
    assert ns["target_value_cny"] == pytest.approx(30000.0) and ns["current_value_cny"] == pytest.approx(0.0)
    assert ns["delta_cny"] == pytest.approx(30000.0) and ns["action"] == "买入"
    notes = " ".join(plan["notes"])
    assert "尚未录入债券/现金" in notes and "单票上限 10.0%" not in notes
    # 口径 A（硬上限 multiple=0）：4 只 × 10% → 股票 40% + 债现 60%，notes 出现封顶说明
    plan_hard = build_rebalance_plan(snap, {**POLICY, "single_stock_cap_multiple": 0.0}, {})
    assert plan_hard["capped_stock_target_pct"] == pytest.approx(40.0)
    assert plan_hard["non_stock"]["target_value_cny"] == pytest.approx(60000.0)
    assert "单票上限 10.0%" in " ".join(plan_hard["notes"])
    # 没有需要调整时 action=不变（把四只都调到目标 10% 再看）
    snap2 = _snap([_item("A", "甲", 10000), _item("B", "乙", 30000)], cash=60000.0)
    pol2 = {**POLICY, "stock_target": 0.40, "bond_target": 0.60, "single_stock_cap": 0.20}
    plan2 = build_rebalance_plan(snap2, pol2, {})
    rows2 = {r["code"]: r for r in plan2["rows"]}
    assert rows2["A"]["action"] == "买入" and rows2["A"]["delta_cny"] == pytest.approx(10000.0)    # 40%/2=20% each → A 目标 20000
    assert rows2["B"]["action"] == "卖出" and rows2["B"]["delta_cny"] == pytest.approx(-10000.0)
    assert plan2["notes"] == [] and plan2["non_stock"]["action"] == "不变"


def test_evaluate_alerts_rebalance_weight_and_ex_dividend():
    items = [_item("601318", "中国平安", 75000, price=50.0, shares=1500.0), _item("601601", "中国太保", 25000, price=25.0, shares=1000.0)]
    snap = _snap(items, cash=0.0)
    snap["summary"]["total_assets"] = 100000.0
    cal = [date(2026, 12, 31)]
    divs = {"601318": [{"ex_date": date(2027, 1, 5), "cash_per_share": 1.5, "bonus_per_share": 0.0}],
            "601601": [{"ex_date": date(2027, 2, 1), "cash_per_share": 1.0, "bonus_per_share": 0.0}]}
    # 12-30：还没到再平衡日 → 单票超限（平安 75% > max(10%, 2×35%)=70%）+ 除权预告（1/5 在 14 天内），没有再平衡日提醒
    a0 = evaluate_alerts(snap, POLICY, {}, cal, divs, date(2026, 12, 30))
    assert [a["rule_type"] for a in a0] == ["weight_cap", "ex_dividend"]
    w = a0[0]
    assert w["severity"] == "P0" and w["code"] == "601318" and w["dedupe_key"] == "weight_cap:601318:2026Q4"
    assert w["facts"]["weight_pct"] == pytest.approx(75.0) and w["facts"]["limit_pct"] == pytest.approx(70.0)
    assert w["facts"]["target_weight_pct"] == pytest.approx(35.0)
    assert "不临时操作" in w["message"]
    # 12-31（季度最后交易日）：再平衡日 + 单票超限 + 除权除息（601318 1/5 在 14 天内；601601 2/1 不在）
    a1 = evaluate_alerts(snap, POLICY, {}, cal, divs, date(2026, 12, 31))
    by_type = {a["rule_type"]: a for a in a1}
    assert set(by_type) == {"rebalance", "weight_cap", "ex_dividend"}
    rb = by_type["rebalance"]
    assert rb["dedupe_key"] == "rebalance:2026Q4" and rb["severity"] == "P0" and rb["period_key"] == "2026Q4"
    assert rb["facts"]["total_assets_cny"] == 100000.0 and len(rb["facts"]["rows"]) == 2
    assert "2026Q4" in rb["title"]
    ex = by_type["ex_dividend"]
    assert ex["severity"] == "P1" and ex["code"] == "601318" and ex["dedupe_key"] == "ex_dividend:601318:2027-01-05"
    assert ex["facts"]["days_until"] == 5 and ex["facts"]["cash_per_share"] == pytest.approx(1.5)
    assert "红利税" in ex["message"]
    # 同一批候选重复评估 → 纯函数结果相同（服务层靠 dedupe_key 幂等）
    assert evaluate_alerts(snap, POLICY, {}, cal, divs, date(2026, 12, 31)) == a1
    # 没有股票 → 不产生再平衡/权重提醒
    assert evaluate_alerts(_snap([], cash=1000.0), POLICY, {}, cal, divs, date(2026, 12, 31)) == []


# ── 服务层：政策 / 逻辑档案 / 提醒事件 ──────────────────────────────────────────

class StubValuation:
    def __init__(self, snapshot):
        self._snap = snapshot

    def snapshot(self, db, today=None):
        return self._snap


def _service(snap, today=date(2026, 12, 31)):
    return AlertService(StubValuation(snap), calendar=[date(2026, 12, 31)],
                        dividend_events={"601318": [{"ex_date": date(2027, 1, 5), "cash_per_share": 1.5, "bonus_per_share": 0.0}]},
                        today_fn=lambda: today)


def _base_snap():
    items = [_item("601318", "中国平安", 75000, price=50.0, shares=1500.0), _item("601601", "中国太保", 25000, price=25.0, shares=1000.0)]
    snap = _snap(items, cash=0.0)
    snap["summary"]["total_assets"] = 100000.0
    return snap


def test_policy_defaults_update_and_validation(db):
    svc = _service(_base_snap())
    p = svc.get_policy(db)
    assert p.stock_target == pytest.approx(0.70) and p.bond_target == pytest.approx(0.30)
    assert p.single_stock_cap == pytest.approx(0.10) and p.single_stock_cap_multiple == 2.0
    assert p.ex_dividend_lookahead_days == 14
    p2 = svc.update_policy(db, {"stock_target": 0.6, "single_stock_cap": 0.15, "single_stock_cap_multiple": 3,
                                "ex_dividend_lookahead_days": 7})
    assert p2.stock_target == pytest.approx(0.6) and p2.bond_target == pytest.approx(0.4)
    assert p2.single_stock_cap == pytest.approx(0.15) and p2.single_stock_cap_multiple == 3.0
    assert p2.ex_dividend_lookahead_days == 7
    d = al.policy_to_dict(p2)
    assert d["stock_target_pct"] == pytest.approx(60.0) and d["bond_target_pct"] == pytest.approx(40.0)
    assert d["single_stock_cap_pct"] == pytest.approx(15.0)
    with pytest.raises(ValueError, match="股票目标"):
        svc.update_policy(db, {"stock_target": 1.2})
    with pytest.raises(ValueError, match="单票上限"):
        svc.update_policy(db, {"single_stock_cap": 0})
    with pytest.raises(ValueError, match="单票上限倍数"):
        svc.update_policy(db, {"single_stock_cap_multiple": 0.5})
    with pytest.raises(ValueError, match="提前天数"):
        svc.update_policy(db, {"ex_dividend_lookahead_days": 99})


def test_theses_upsert_and_validation(db):
    svc = _service(_base_snap())
    t = svc.upsert_thesis(db, "sh601318", {"buy_reason": "寿险负债端改善", "sell_conditions": "NBV 连续两年负增长",
                                            "target_price": 80, "valuation_range": "PEV 0.5–0.7x", "target_weight": 0.2})
    assert t.code == "601318" and t.target_price == 80.0 and t.target_weight == pytest.approx(0.2)
    m = svc.theses_map(db)
    assert m["601318"]["buy_reason"] == "寿险负债端改善"
    d = al.thesis_to_dict(t)
    assert d["target_weight_pct"] == pytest.approx(20.0)
    # 局部更新：只改一个字段不覆盖其它
    t2 = svc.upsert_thesis(db, "601318", {"target_price": 90})
    assert t2.target_price == 90.0 and t2.buy_reason == "寿险负债端改善"
    # 清空
    t3 = svc.upsert_thesis(db, "601318", {"target_weight": None, "target_price": None})
    assert t3.target_weight is None and t3.target_price is None
    with pytest.raises(ValueError, match="目标权重"):
        svc.upsert_thesis(db, "601318", {"target_weight": 1.5})
    with pytest.raises(ValueError, match="目标价"):
        svc.upsert_thesis(db, "601318", {"target_price": -1})
    svc.delete_thesis(db, "601318")
    assert svc.theses_map(db) == {}
    with pytest.raises(ValueError, match="不存在"):
        svc.delete_thesis(db, "601318")


def test_evaluate_idempotent_snapshot_read_ack(db):
    svc = _service(_base_snap())
    r1 = svc.evaluate(db)
    assert r1["created"] == 3 and r1["candidates"] == 3 and r1["today"] == "2026-12-31"
    r2 = svc.evaluate(db)
    assert r2["created"] == 0 and r2["candidates"] == 3        # 幂等：同一 dedupe_key 不重复写入
    snap = svc.snapshot(db)
    assert snap["unread"] == 3 and len(snap["alerts"]) == 3
    assert snap["next_rebalance"] == "2026-12-31"
    types = [a["rule_type"] for a in snap["alerts"]]
    assert set(types[:2]) == {"rebalance", "weight_cap"} and types[2] == "ex_dividend"   # P0 在前，P1 除权在后
    assert snap["policy"]["stock_target_pct"] == pytest.approx(70.0)
    assert any("尚未录入债券/现金" in w for w in snap["warnings"])
    ev = snap["alerts"][0]
    e_read = svc.mark_read(db, ev["id"])
    assert e_read.status == "read"
    assert svc.snapshot(db)["unread"] == 2
    e_ack = svc.ack(db, ev["id"], "hold", "继续拿")
    assert e_ack.status == "acked" and e_ack.ack_action == "hold" and e_ack.ack_note == "继续拿" and e_ack.acked_at
    assert svc.snapshot(db)["unread"] == 2
    with pytest.raises(ValueError, match="sold"):
        svc.ack(db, ev["id"], "buy")
    with pytest.raises(ValueError, match="不存在"):
        svc.mark_read(db, 9999)
    with pytest.raises(ValueError, match="不存在"):
        svc.ack(db, 9999, "sold")


class MutableValuation:
    def __init__(self, snapshot):
        self.snap = snapshot

    def snapshot(self, db, today=None):
        return self.snap


def test_evaluate_refreshes_facts_auto_resolves_and_reopens(db):
    mval = MutableValuation(_base_snap())   # 平安 75%、太保 25%
    svc = AlertService(mval, calendar=[date(2026, 12, 31)], dividend_events={}, today_fn=lambda: date(2026, 12, 31))
    r1 = svc.evaluate(db)
    assert (r1["created"], r1["updated"], r1["resolved"]) == (2, 0, 0)   # 再平衡日 + 平安单票超限
    assert (svc.evaluate(db)["created"], svc.evaluate(db)["updated"]) == (0, 0)
    ev_wc = [a for a in svc.snapshot(db)["alerts"] if a["rule_type"] == "weight_cap"][0]
    assert ev_wc["facts"]["weight_pct"] == pytest.approx(75.0)
    # 平安降到 30%、现金 45% → 平安不再超限（自动解除），再平衡清单更新
    items2 = [_item("601318", "中国平安", 30000, price=50.0, shares=600.0), _item("601601", "中国太保", 25000, price=25.0, shares=1000.0)]
    snap2 = _snap(items2, cash=45000.0)
    snap2["summary"]["total_assets"] = 100000.0
    mval.snap = snap2
    r3 = svc.evaluate(db)
    assert r3["created"] == 0 and r3["resolved"] == 1 and r3["updated"] == 1     # 再平衡 facts 变了
    snap_after = svc.snapshot(db)
    wc = [a for a in snap_after["alerts"] if a["rule_type"] == "weight_cap"][0]
    assert wc["status"] == "acked" and wc["ack_action"] == "resolved" and "解除" in (wc["ack_note"] or "")
    rb = [a for a in snap_after["alerts"] if a["rule_type"] == "rebalance"][0]
    assert rb["status"] == "unread" and rb["facts"]["non_stock"]["cash"] == pytest.approx(45000.0)
    # 用户已处理（继续持有）的提醒：之后 facts 再变也不更新
    svc.ack(db, rb["id"], "hold", "已看过")
    mval.snap = _base_snap()                # 平安又回到 75%
    r4 = svc.evaluate(db)
    assert r4["created"] == 0 and r4["resolved"] == 0 and r4["updated"] == 1    # 只有被自动解除的 weight_cap 重新打开
    snap_final = svc.snapshot(db)
    wc2 = [a for a in snap_final["alerts"] if a["rule_type"] == "weight_cap"][0]
    assert wc2["status"] == "unread" and wc2["ack_action"] is None and wc2["facts"]["weight_pct"] == pytest.approx(75.0)
    rb2 = [a for a in snap_final["alerts"] if a["rule_type"] == "rebalance"][0]
    assert rb2["status"] == "acked" and rb2["ack_action"] == "hold" and rb2["facts"]["non_stock"]["cash"] == pytest.approx(45000.0)


# ── HTTP 接口 / 前端契约 ─────────────────────────────────────────────────────────

def _reload_app_modules() -> None:
    for key in list(sys.modules):
        if key != "app" and key.startswith("app."):
            sys.modules.pop(key, None)


class FakeMarket:
    def __init__(self, rows):
        self.rows = rows

    def fetch_history_with_source(self, code, start, end):
        p = pd.Timestamp(start)
        d = pd.DataFrame({"日期": pd.to_datetime(self.rows["日期"]), "开盘": self.rows["收盘"], "最高": self.rows["收盘"],
                          "最低": self.rows["收盘"], "收盘": self.rows["收盘"], "成交量": 1.0})
        d = d[d["日期"] >= p]
        if code not in self.rows["_codes"]:
            raise RuntimeError("无行情")
        return d.reset_index(drop=True), "测试前复权"


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_url = "sqlite:///" + str((tmp_path / "alerts_http.db").resolve()).replace("\\", "/")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SKIP_AI_API", "1")
    monkeypatch.chdir(PROJECT_ROOT)
    _reload_app_modules()
    from app.config import get_settings

    get_settings.cache_clear()
    from fastapi.testclient import TestClient

    from app.main import alert_service, analysis_service, app, holdings_service, valuation_service

    monkeypatch.setattr(analysis_service, "_maintenance_loop", lambda: None)
    rows = {"日期": ["2026-12-01", "2026-12-15", "2026-12-29"], "收盘": [10.0, 10.0, 10.0], "_codes": {"601318", "601601"}}
    monkeypatch.setattr(valuation_service, "market", FakeMarket(rows))
    monkeypatch.setattr(valuation_service, "quote_provider", None)
    monkeypatch.setattr(holdings_service, "quote_provider", None)
    monkeypatch.setattr(alert_service, "calendar", [date(2026, 12, 31)])
    monkeypatch.setattr(alert_service, "_dividend_events",
                        {"601318": [{"ex_date": date(2027, 1, 5), "cash_per_share": 1.5, "bonus_per_share": 0.0}]})
    monkeypatch.setattr(alert_service, "_today_fn", lambda: date(2026, 12, 31))
    with TestClient(app) as c:
        yield c
    from app.config import get_settings as live_settings

    live_settings.cache_clear()


def test_http_alerts_flow(client):
    # 建 2 只持仓：平安 7500 股、太保 2500 股，价 10 → 市值 75000 / 25000（总资产 10 万）
    for code, name, shares in [("601318", "中国平安", 7500), ("601601", "中国太保", 2500)]:
        r = client.post("/api/holdings", json={"code": code, "name": name, "shares": shares, "buy_date": "2026-12-01"})
        assert r.status_code == 200, r.text
    # 政策默认值
    r = client.get("/api/policy")
    assert r.status_code == 200 and r.json()["stock_target_pct"] == 70.0 and r.json()["bond_target_pct"] == 30.0
    r = client.patch("/api/policy", json={"stock_target": 0.65, "single_stock_cap": 0.12})
    assert r.status_code == 200 and r.json()["bond_target_pct"] == pytest.approx(35.0) and r.json()["single_stock_cap_pct"] == 12.0
    r = client.patch("/api/policy", json={"stock_target": 0.65})   # 恢复 70/30 以免影响后续权重用例
    assert r.status_code == 200
    r = client.patch("/api/policy", json={"stock_target": 0.70, "single_stock_cap": 0.10})
    assert r.status_code == 200
    r = client.patch("/api/policy", json={"stock_target": 5})
    assert r.status_code == 422

    # 逻辑档案：写入 / 读取 / 校验 / 删除
    r = client.put("/api/theses/601318", json={"buy_reason": "低估 + 高股息", "sell_conditions": "逻辑破坏",
                                                "target_price": 80, "target_weight": 0.15})
    assert r.status_code == 200, r.text
    assert r.json()["target_weight_pct"] == pytest.approx(15.0)
    assert client.get("/api/theses").json()[0]["code"] == "601318"
    assert client.put("/api/theses/601318", json={"target_weight": 2}).status_code == 422
    # 先删掉，后续按默认等权（raw 35% → 上限 70%）验证
    assert client.delete("/api/theses/601318").status_code == 200
    assert client.delete("/api/theses/601318").status_code == 404

    # 评估（2026-12-31 = 季度最后交易日）：再平衡日 + 平安单票超限 + 平安除权除息
    r = client.post("/api/alerts/evaluate")
    assert r.status_code == 200
    assert r.json()["created"] == 3
    assert client.post("/api/alerts/evaluate").json()["created"] == 0      # 幂等
    ac = client.get("/api/alerts").json()
    assert ac["unread"] == 3 and len(ac["alerts"]) == 3
    assert ac["next_rebalance"] == "2026-12-31" and ac["policy"]["stock_target_pct"] == 70.0
    assert any("尚未录入债券/现金" in w for w in ac["warnings"])
    by_type = {a["rule_type"]: a for a in ac["alerts"]}
    assert set(by_type) == {"rebalance", "weight_cap", "ex_dividend"}
    rb = by_type["rebalance"]
    rows = {r["code"]: r for r in rb["facts"]["rows"]}
    assert rows["601318"]["action"] == "卖出" and rows["601318"]["target_value_cny"] == pytest.approx(35000.0)
    assert by_type["weight_cap"]["code"] == "601318"
    assert by_type["ex_dividend"]["code"] == "601318" and by_type["ex_dividend"]["facts"]["days_until"] == 5

    # 已读 / 已处理
    aid = by_type["weight_cap"]["id"]
    r = client.post(f"/api/alerts/{aid}/read")
    assert r.status_code == 200 and r.json()["status"] == "read"
    assert client.get("/api/alerts").json()["unread"] == 2
    r = client.post(f"/api/alerts/{aid}/ack", json={"action": "hold", "note": "下季度再平衡时修剪"})
    assert r.status_code == 200 and r.json()["status"] == "acked" and r.json()["ack_action"] == "hold"
    assert client.post(f"/api/alerts/{aid}/ack", json={"action": "buy"}).status_code == 422
    assert client.post("/api/alerts/9999/read").status_code == 404
    assert client.post("/api/alerts/9999/ack", json={"action": "sold"}).status_code == 404
    # 改政策后重新评估：季度内不重复生成（dedupe_key 已存在）
    client.patch("/api/policy", json={"stock_target": 0.60})
    assert client.post("/api/alerts/evaluate").json()["created"] == 0
