# -*- coding: utf-8 -*-
"""持仓分析（agent 工作流）：上下文导出、报告 front-matter 解析、只读报告接口、前端契约。全部离线。"""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.services import alerts as al
from app.services import holdings_analysis as ha
from app.services.alerts import AlertService
from app.services.holdings_analysis import (
    HoldingAnalysisService,
    build_context,
    build_agent_prompt,
    delete_report,
    latest_thesis_statuses,
    list_reports,
    parse_report,
    read_report,
    render_context_markdown,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 31)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    Base.metadata.create_all(bind=engine)
    try:
        yield session
    finally:
        session.close()


def _holding(code, name, mv, price, shares, asset_class="stock", currency="CNY", cost=10.0, cost_fx=None):
    return {
        "id": 1, "code": code, "name": name, "asset_class": asset_class, "currency": currency, "shares": shares,
        "cost_price": cost, "buy_date": "2026-12-01", "price": price, "prev_close": price - 0.2,
        "change_pct": 1.2, "market_value_cny": mv, "weight_pct": None, "pnl_cny": mv * 0.1, "pnl_pct": 10.0,
        "peak_price": price + 1.0, "peak_date": "2026-12-15", "drawdown_pct": -5.0,
        "quote_date": "2026-12-31", "quote_time": "2026-12-31 15:00:00", "realtime": True,
        "quote_source": "测试", "quote_error": None, "note": None,
    }


def _snap(items, cash=0.0, fx=0.85):
    total = sum(float(i["market_value_cny"]) for i in items) + cash
    by_class: dict[str, float] = {}
    for i in items:
        by_class[i["asset_class"]] = by_class.get(i["asset_class"], 0.0) + float(i["market_value_cny"])
        i["weight_pct"] = round(float(i["market_value_cny"]) / total * 100.0, 2)
    return {
        "as_of": "2026-12-31", "account": {"cash": cash}, "fx": {"HKDCNY": fx, "source": "测试"},
        "items": items,
        "summary": {"total_assets": total, "market_value": total - cash, "cash": cash, "total_cost": total * 0.9,
                    "total_pnl": total * 0.1, "total_pnl_pct": 11.11, "today_pnl": 100.0, "position_pct": 100.0,
                    "by_class": by_class, "count": len(items), "missing_quotes": 0, "cost_missing": 0},
    }


def _base_snap():
    items = [_holding("601318", "中国平安", 75000.0, 50.0, 1500.0), _holding("601601", "中国太保", 25000.0, 25.0, 1000.0)]
    return _snap(items, cash=0.0)


class StubValuation:
    def __init__(self, snapshot):
        self._snap = snapshot

    def snapshot(self, db, today=None):
        return self._snap


def _service(snap=None):
    val = StubValuation(snap or _base_snap())
    alerts = AlertService(val, calendar=[date(2026, 12, 31)],
                          dividend_events={"601318": [{"ex_date": date(2027, 1, 5), "cash_per_share": 1.5, "bonus_per_share": 0.0}],
                                           "601601": [{"ex_date": date(2027, 3, 1), "cash_per_share": 1.0, "bonus_per_share": 0.0}]},
                          today_fn=lambda: TODAY)
    return HoldingAnalysisService(val, alerts), alerts


# ── 纯函数：上下文 + Markdown ───────────────────────────────────────────────────

def test_build_context_and_markdown():
    snap = _base_snap()
    snap["items"][1]["cost_price"] = None          # 缺成本
    alert_snap = {
        "policy": {"stock_target": 0.70, "bond_target": 0.30, "stock_target_pct": 70.0, "bond_target_pct": 30.0,
                   "single_stock_cap": 0.10, "single_stock_cap_pct": 10.0, "single_stock_cap_multiple": 2.0,
                   "rebalance_rule": "quarterly_last_trading_day", "ex_dividend_lookahead_days": 14},
        "next_rebalance": "2026-12-31",
        "warnings": ["尚未录入债券/现金（政策目标 30%）"],
        "alerts": [
            {"id": 1, "severity": "P0", "rule_type": "weight_cap", "rule_label": "单票权重超限", "code": "601318",
             "title": "中国平安 单票权重超限：75.0% > 70.0%", "message": "到下一个再平衡日修剪", "status": "unread",
             "created_at": "2026-12-31 01:00:00"},
            {"id": 2, "severity": "P1", "rule_type": "ex_dividend", "rule_label": "除权除息", "code": "601318",
             "title": "已处理的提醒", "message": "x", "status": "acked", "created_at": "2026-12-31 01:00:00"},
        ],
    }
    theses = [
        {"code": "601318", "buy_reason": "低估 + 高股息", "sell_conditions": "NBV 连续两年负增长", "target_price": 80,
         "valuation_range": "PEV 0.5–0.7x", "target_weight": 0.2, "target_weight_pct": 20.0, "updated_at": None},
    ]
    divs = {"601318": [{"ex_date": date(2027, 1, 5), "cash_per_share": 1.5, "bonus_per_share": 0.0}],
            "601601": [{"ex_date": date(2027, 3, 1), "cash_per_share": 1.0, "bonus_per_share": 0.0}]}
    ctx = build_context(snapshot=snap, alert_snapshot=alert_snap, theses=theses, dividend_events=divs, today=TODAY)
    assert ctx["date"] == "2026-12-31" and ctx["playbook"] == "docs/agent_playbooks/holdings_review.md"
    assert [h["code"] for h in ctx["holdings"]] == ["601318", "601601"]
    assert ctx["rebalance_plan"]["rows"] and len(ctx["rebalance_plan"]["rows"]) == 2
    # 未处理提醒只留 unread/read（acked 过滤）
    assert [a["id"] for a in ctx["open_alerts"]] == [1]
    # 除权只留 30 天内的（601318 1/5 在窗口内；601601 3/1 不在）
    assert [d["code"] for d in ctx["upcoming_dividends"]] == ["601318"]
    # 逻辑档案 filled 标记
    by = {t["code"]: t for t in ctx["theses"]}
    assert by["601318"]["filled"] is True and by["601601"]["filled"] is False
    # 数据完整性 warnings
    joined = " ".join(ctx["warnings"])
    assert "尚未录入债券/现金" in joined and "未填成本价" in joined and "未填逻辑档案" in joined
    # output_contract
    oc = ctx["output_contract"]
    assert oc["file"] == "data/analysis/report_2026-12-31.md"
    assert set(oc["front_matter"]["thesis_status"]) == {"601318", "601601"}
    json.dumps(ctx, ensure_ascii=False)  # 可 JSON 序列化
    md = render_context_markdown(ctx)
    for token in ["# 持仓分析上下文 · 2026-12-31", "## 1. 投资政策", "## 2. 持仓快照", "## 3. 按政策算出的再平衡清单",
                  "## 4. 逻辑档案", "## 5. 未处理提醒", "## 6. 未来", "## 7. 任务与输出格式",
                  "601318", "中国平安", "低估 + 高股息", "docs/agent_playbooks/holdings_review.md",
                  "data/analysis/report_2026-12-31.md", '"thesis_status"', "intact=完好"]:
        assert token in md, token
    prompt = build_agent_prompt("2026-12-31")
    assert "docs/agent_playbooks/holdings_review.md" in prompt and "data/analysis/context_2026-12-31.md" in prompt
    assert "data/analysis/report_2026-12-31.md" in prompt and "intact|watch|broken|unknown" in prompt


# ── 报告解析 ─────────────────────────────────────────────────────────────────────

def test_parse_report_front_matter_and_latest_statuses():
    text = ('\ufeff---\n{"date": "2026-12-31", "model": "opencode-go/x", "thesis_status": {"601318": "watch", "601601": "bogus"}}\n---\n'
            '# 持仓分析报告 · 2026-12-31\n\n正文 **粗体**\n')
    meta, body = parse_report(text)
    assert meta["date"] == "2026-12-31" and meta["model"] == "opencode-go/x"
    assert meta["thesis_status"]["601318"] == "watch"
    assert body.startswith("# 持仓分析报告") and "---" not in body.splitlines()[0]
    # 非法 JSON / 没有 front-matter → 不报错，当作没有 meta
    meta2, body2 = parse_report("---\nnot json\n---\n正文")
    assert meta2 == {} and body2.startswith("---")
    meta3, body3 = parse_report("# 只有正文")
    assert meta3 == {} and body3 == "# 只有正文"
    # 非法状态值归为 unknown
    report = {"name": "report_2026-12-31.md", "date": "2026-12-31", "thesis_status": {"601318": "watch", "601601": "unknown"}}
    latest = latest_thesis_statuses([report])
    assert latest["601318"] == {"status": "watch", "label": "需观察", "date": "2026-12-31", "report": "report_2026-12-31.md"}
    assert latest["601601"]["label"] == "未知"
    assert latest_thesis_statuses([{"name": "x", "date": "d", "thesis_status": {}}]) == {}


# ── 服务层：导出上下文 + 报告读写（文件落在 APP_DATA_DIR/analysis） ───────────────

def test_service_export_context_and_report_files(db):
    svc, alerts = _service()
    alerts.upsert_thesis(db, "601318", {"buy_reason": "低估 + 高股息", "sell_conditions": "NBV 连续两年负增长"})
    assert alerts.evaluate(db)["created"] == 3          # 先评估一次，上下文中才有未处理提醒
    res = svc.export_context(db)
    assert res["date"] == "2026-12-31" and res["items"] == 2 and res["alerts"] >= 1
    assert res["context_rel"] == "data/analysis/context_2026-12-31.md"
    assert res["report_name"] == "report_2026-12-31.md"
    d = ha.analysis_dir()
    md_file = d / "context_2026-12-31.md"
    json_file = d / "context_2026-12-31.json"
    assert md_file.exists() and json_file.exists()
    md = md_file.read_text(encoding="utf-8")
    assert "低估 + 高股息" in md and "601318" in md and "任务与输出格式" in md
    ctx = json.loads(json_file.read_text(encoding="utf-8"))
    assert ctx["date"] == "2026-12-31" and len(ctx["holdings"]) == 2
    assert res["prompt"] == build_agent_prompt("2026-12-31", "data/analysis/report_2026-12-31.md")
    assert res["markdown"] == md

    # 还没有报告
    assert list_reports() == [] and latest_thesis_statuses() == {}
    # 写一份报告（模拟 agent 产出：JSON front-matter + markdown）
    report = d / "report_2026-12-31.md"
    report.write_text('---\n{"date": "2026-12-31", "model": "opencode-go/test", "thesis_status": {"601318": "watch", "601601": "intact"}}\n---\n'
                      '# 持仓分析报告 · 2026-12-31\n\n## 摘要\n- 平安：需观察（watch）\n', encoding="utf-8")
    reports = list_reports()
    assert len(reports) == 1
    r = reports[0]
    assert r["name"] == "report_2026-12-31.md" and r["title"] == "持仓分析报告 · 2026-12-31"
    assert r["date"] == "2026-12-31" and r["model"] == "opencode-go/test"
    assert r["thesis_status"] == {"601318": "watch", "601601": "intact"}
    assert latest_thesis_statuses(reports)["601318"]["label"] == "需观察"
    assert latest_thesis_statuses(reports)["601601"]["label"] == "完好"
    # context_*.md 不会被当成报告
    assert all(not x["name"].startswith("context_") for x in reports)
    full = read_report("report_2026-12-31.md")
    assert full["markdown"].startswith("---") and full["body"].startswith("# 持仓分析报告")
    # 文件名校验 / 不存在
    for bad in ("context_2026-12-31.md", "../evil.md", "a.txt", "sub/dir.md", ""):
        with pytest.raises(ValueError):
            read_report(bad)
        with pytest.raises(ValueError):
            delete_report(bad)
    with pytest.raises(ValueError, match="不存在"):
        read_report("report_2099-01-01.md")
    delete_report("report_2026-12-31.md")
    assert list_reports() == []
    with pytest.raises(ValueError, match="不存在"):
        delete_report("report_2026-12-31.md")


# ── HTTP 接口 / 前端契约 ─────────────────────────────────────────────────────────

def _reload_app_modules() -> None:
    for key in list(sys.modules):
        if key != "app" and key.startswith("app."):
            sys.modules.pop(key, None)


class FakeMarket:
    def __init__(self, codes):
        self.codes = set(codes)

    def fetch_history_with_source(self, code, start, end):
        if code not in self.codes:
            raise RuntimeError("无行情")
        import pandas as pd

        return pd.DataFrame({
            "日期": pd.to_datetime(["2026-12-01", "2026-12-15", "2026-12-29"]),
            "开盘": [10.0, 10.0, 10.0], "最高": [10.0, 10.0, 10.0], "最低": [10.0, 10.0, 10.0],
            "收盘": [10.0, 10.0, 10.0], "成交量": 1.0,
        }), "测试前复权"


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_url = "sqlite:///" + str((tmp_path / "review_http.db").resolve()).replace("\\", "/")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SKIP_AI_API", "1")
    monkeypatch.chdir(PROJECT_ROOT)
    _reload_app_modules()
    from app.config import get_settings

    get_settings.cache_clear()
    from fastapi.testclient import TestClient

    from app.main import alert_service, analysis_service, app, holdings_service, valuation_service

    monkeypatch.setattr(analysis_service, "_maintenance_loop", lambda: None)
    monkeypatch.setattr(valuation_service, "market", FakeMarket({"601318", "601601"}))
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


def test_http_review_flow(client, tmp_path, monkeypatch):
    home = client.get("/")
    assert home.status_code == 200
    html = home.text
    for token in ['data-page="review"', 'id="page-review"', 'id="review-export-btn"', 'id="review-copy-prompt-btn"',
                  'id="review-context-meta"', 'id="review-context-pre"', 'id="review-report-list"',
                  'id="review-report-view"', 'id="review-refresh-btn"', 'id="review-proposals"', 'id="review-pending"',
                  'id="thesis-history"', ".claude/skills/holdings-review/SKILL.md", "python -m app.cli report submit"]:
        assert token in html, token
    js = (PROJECT_ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for token in ["function renderMarkdown", "function loadReview", "function loadReviewStatuses",
                  "function renderReviewReports", "function openReviewReport", "function exportReviewContext",
                  "function copyReviewPrompt", "function deleteReviewReport", "POST('/analysis/context'",
                  "GET('/analysis/reports')", "'/analysis/reports/' + encodeURIComponent(name)",
                  "page === 'review'", "最近复核", "function renderReviewProposals", "function renderReviewPending",
                  "function acceptProposal", "function rejectProposal", "function loadThesisHistory",
                  "GET('/analysis/pending')", "GET('/proposals?status=pending')", "/accept", "/reject"]:
        assert token in js, token

    # 建 2 只持仓
    for code, name, shares in [("601318", "中国平安", 7500), ("601601", "中国太保", 2500)]:
        r = client.post("/api/holdings", json={"code": code, "name": name, "shares": shares, "buy_date": "2026-12-01"})
        assert r.status_code == 200, r.text
    client.put("/api/theses/601318", json={"buy_reason": "低估 + 高股息", "sell_conditions": "逻辑破坏"})

    # 导出上下文
    r = client.post("/api/analysis/context", json={})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["date"] == "2026-12-31" and res["items"] == 2
    assert res["context_rel"] == "data/analysis/context_2026-12-31.md"
    assert "docs/agent_playbooks/holdings_review.md" in res["prompt"]
    assert "低估 + 高股息" in res["markdown"] and "7. 任务与输出格式" in res["markdown"]
    adir = Path(os.environ["APP_DATA_DIR"]) / "analysis"
    assert (adir / "context_2026-12-31.md").exists() and (adir / "context_2026-12-31.json").exists()

    # 还没有报告
    r = client.get("/api/analysis/reports")
    assert r.status_code == 200 and r.json()["reports"] == [] and r.json()["latest_statuses"] == {}

    # 模拟 agent 写报告（含 JSON front-matter）
    (adir / "report_2026-12-31.md").write_text(
        '---\n{"date": "2026-12-31", "model": "opencode-go/x", "thesis_status": {"601318": "watch", "601601": "intact"}}\n---\n'
        '# 持仓分析报告 · 2026-12-31\n\n- 平安：需观察\n', encoding="utf-8")
    r = client.get("/api/analysis/reports")
    body = r.json()
    assert len(body["reports"]) == 1 and body["reports"][0]["name"] == "report_2026-12-31.md"
    assert body["latest_statuses"]["601318"]["label"] == "需观察"
    assert body["status_labels"]["intact"] == "完好"
    r = client.get("/api/analysis/reports/report_2026-12-31.md")
    assert r.status_code == 200 and "平安：需观察" in r.json()["body"]
    assert client.get("/api/analysis/reports/context_2026-12-31.md").status_code == 400
    assert client.get("/api/analysis/reports/report_2099-01-01.md").status_code == 404
    r = client.delete("/api/analysis/reports/report_2026-12-31.md")
    assert r.status_code == 200
    assert client.get("/api/analysis/reports").json()["reports"] == []
    assert client.delete("/api/analysis/reports/report_2099-01-01.md").status_code == 404


def test_playbook_file_exists_and_covers_contract():
    p = PROJECT_ROOT / "docs" / "agent_playbooks" / "holdings_review.md"
    text = p.read_text(encoding="utf-8")
    for token in ["thesis_status", "intact", "watch", "broken", "unknown", "data/analysis/report_",
                  "不预测短期涨跌", "不构成投资建议", "只读", "再平衡清单"]:
        assert token in text, token
