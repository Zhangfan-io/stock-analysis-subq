# -*- coding: utf-8 -*-
"""策略闭环：报告提交门（report submit）、agent 提案（pending/采纳/拒绝）、策略版本历史、待分析任务、本地 CLI。全部离线。"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Holding, Proposal, StrategyRevision
from app.services import holdings_analysis as ha
from app.services.alerts import AlertService
from app.services.holdings_analysis import pending_tasks
from app.services.proposals import ProposalService, submit_report, validate_report_meta

TODAY = date(2026, 12, 31)
PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def _add_holdings(db, *codes: str) -> None:
    for code, name in zip(codes, ["中国平安", "中国太保", "中国太保H", "中国人寿H"][: len(codes)]):
        db.add(Holding(code=code, name=name, shares=1000.0, asset_class="stock", buy_date=date(2026, 12, 1)))
    db.commit()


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


def _base_snap():
    snap = _snap([_item("601318", "中国平安", 75000.0, shares=1500.0), _item("601601", "中国太保", 25000.0, shares=1000.0)])
    snap["summary"]["total_assets"] = 100000.0
    return snap


class StubValuation:
    def __init__(self, snapshot):
        self._snap = snapshot

    def snapshot(self, db, today=None):
        return self._snap


def _alert_service(snap=None):
    return AlertService(StubValuation(snap or _base_snap()), calendar=[date(2026, 12, 31)],
                        dividend_events={"601318": [{"ex_date": date(2027, 1, 5), "cash_per_share": 1.5, "bonus_per_share": 0.0}]},
                        today_fn=lambda: TODAY)


def _report(meta: dict, body: str = "# 持仓分析报告 · 2026-12-31\n\n## 一句话摘要\n测试\n") -> str:
    return "---\n" + json.dumps(meta, ensure_ascii=False) + "\n---\n" + body


def _valid_meta(**over):
    meta = {
        "date": "2026-12-31", "model": "opencode-go/test", "task": "review",
        "thesis_status": {"601318": "watch", "601601": "intact"},
        "proposals": [
            {"kind": "thesis_update", "code": "601318",
             "changes": {"sell_conditions": "NBV 连续两年负增长", "target_weight": 0.2},
             "rationale": "补充可验证的卖出条件", "evidence": ["context_2026-12-31.md §4"]},
            {"kind": "policy_update", "changes": {"single_stock_cap": 0.15},
             "rationale": "4 只持仓 × 10% 上限与 70% 股票目标冲突", "evidence": ["context_2026-12-31.md §1"]},
        ],
        "sources": [{"ref": "data/analysis/context_2026-12-31.md", "date": "2026-12-31"}],
    }
    meta.update(over)
    return meta


# ── 提交门校验 ─────────────────────────────────────────────────────────────────

def test_validate_report_meta_errors_and_normalization():
    codes = ["601318", "601601"]
    # 缺 / 坏 front-matter
    errs, props, d = validate_report_meta({}, codes)
    assert errs and d is None and props == []
    # 日期/model/状态缺漏/未知代码/非法状态
    errs, _, d = validate_report_meta({"date": "2026/12/31", "model": " ", "thesis_status": {"601318": "watch", "999999": "intact"}}, codes)
    joined = "\n".join(errs)
    assert "date" in joined and "model" in joined and "缺少持仓 601601" in joined and "未知代码 999999" in joined and d is None
    errs, _, _ = validate_report_meta({"date": "2026-12-31", "model": "x", "thesis_status": {"601318": "bogus", "601601": "intact"}}, codes)
    assert any("非法" in e for e in errs)
    errs, _, _ = validate_report_meta({"date": "2026-12-31", "model": "x", "thesis_status": {"601318": "intact", "601601": "intact"},
                                       "proposals": "nope", "sources": "nope"}, codes)
    assert any("proposals" in e for e in errs) and any("sources" in e for e in errs)

    # 提案各项校验
    base = {"date": "2026-12-31", "model": "x", "thesis_status": {"601318": "intact", "601601": "intact"}}
    bad_props = [
        {"kind": "bad_kind", "changes": {"x": 1}, "rationale": "r", "evidence": ["e"]},
        {"kind": "thesis_update", "code": "601318", "changes": {}, "rationale": "r", "evidence": ["e"]},
        {"kind": "thesis_update", "code": "601318", "changes": {"buy_reason": "x"}},                      # 缺 rationale/evidence
        {"kind": "thesis_update", "code": "601318", "changes": {"buy_reason": "x"}, "rationale": "r", "evidence": []},
        {"kind": "thesis_update", "code": "999999", "changes": {"buy_reason": "x"}, "rationale": "r", "evidence": ["e"]},
        {"kind": "thesis_update", "code": "601318", "changes": {"unknown_field": 1}, "rationale": "r", "evidence": ["e"]},
        {"kind": "thesis_update", "code": "601318", "changes": {"target_weight": 1.5}, "rationale": "r", "evidence": ["e"]},
        {"kind": "thesis_update", "code": "601318", "changes": {"target_price": -1}, "rationale": "r", "evidence": ["e"]},
        {"kind": "policy_update", "changes": {"single_stock_cap": 2}, "rationale": "r", "evidence": ["e"]},
        {"kind": "policy_update", "changes": {"unknown": 1}, "rationale": "r", "evidence": ["e"]},
        "not-a-dict",
    ]
    errs, props, _ = validate_report_meta({**base, "proposals": bad_props}, codes)
    assert len(errs) >= len(bad_props) and props == []
    # 合法提案：代码归一化（sh601318 / 02601.hk）、policy 不需要 code
    good = {"date": "2026-12-31", "model": "x", "thesis_status": {"601318": "intact", "601601": "intact"},
            "proposals": [
                {"kind": "thesis_update", "code": "sh601318", "changes": {"target_weight": 0.15, "buy_reason": "x"},
                 "rationale": "r", "evidence": ["e"]},
                {"kind": "policy_update", "changes": {"stock_target": 0.6, "ex_dividend_lookahead_days": 7},
                 "rationale": "r", "evidence": ["e"]},
            ]}
    errs, props, d = validate_report_meta(good, codes)
    assert errs == [] and d == "2026-12-31" and len(props) == 2
    assert props[0]["code"] == "601318" and props[0]["changes"]["target_weight"] == 0.15
    assert props[1]["code"] is None and props[1]["changes"]["stock_target"] == 0.6


def test_submit_report_gate_files_and_pending_replacement(db):
    _add_holdings(db, "601318", "601601")
    # 不合法：不写文件、不落库
    bad = submit_report(db, _report({"date": "2026-12-31", "model": "x", "thesis_status": {"601318": "intact"}}))
    assert bad["ok"] is False and any("601601" in e for e in bad["errors"])
    assert ha.list_reports() == [] and db.scalars(select(Proposal)).all() == []
    # 文件名越权
    r = submit_report(db, _report(_valid_meta()), filename="../evil.md")
    assert r["ok"] is False and ha.list_reports() == []
    r = submit_report(db, _report(_valid_meta()), filename="context_2026-12-31.md")
    assert r["ok"] is False and ha.list_reports() == []
    # 缺文件名：默认 report_<date>.md
    r = submit_report(db, _report(_valid_meta()))
    assert r["ok"] is True and r["name"] == "report_2026-12-31.md" and r["proposals_created"] == 2
    assert r["thesis_status"] == {"601318": "watch", "601601": "intact"}
    assert r["thesis_status_labels"]["601318"] == "需观察"
    assert (ha.analysis_dir() / "report_2026-12-31.md").exists()
    props = list(db.scalars(select(Proposal).order_by(Proposal.id.asc())).all())
    assert [p.status for p in props] == ["pending", "pending"]
    assert props[0].kind == "thesis_update" and props[0].code == "601318" and props[0].report_name == "report_2026-12-31.md"
    assert props[1].kind == "policy_update" and props[1].code is None

    # 重交同报告：旧的 pending 被替换；已处理（accepted）的保留
    svc = ProposalService(_alert_service())
    svc.accept(db, props[1].id)
    meta = _valid_meta(proposals=[_valid_meta()["proposals"][0]])
    r2 = submit_report(db, _report(meta))
    assert r2["ok"] is True and r2["proposals_created"] == 1
    props2 = list(db.scalars(select(Proposal).order_by(Proposal.id.asc())).all())
    assert sorted(p.status for p in props2) == ["accepted", "pending"]
    assert len(ha.list_reports()) == 1


# ── 提案采纳 / 拒绝 / 版本历史 ──────────────────────────────────────────────────

def test_proposal_accept_reject_and_revisions(db):
    _add_holdings(db, "601318", "601601")
    alerts = _alert_service()
    svc = ProposalService(alerts)
    # 手动写入逻辑档案 → 产生 manual 版本
    alerts.upsert_thesis(db, "601318", {"buy_reason": "低估 + 高股息", "sell_conditions": "旧条件"})
    alerts.update_policy(db, {"stock_target": 0.70})
    revs = svc.list_revisions(db)
    assert [(r["target"], r["source"], r["code"]) for r in revs] == [("policy", "manual", None), ("thesis", "manual", "601318")]
    assert revs[1]["changes"]["buy_reason"] == "低估 + 高股息"

    r = submit_report(db, _report(_valid_meta()))
    assert r["ok"] is True
    pending = svc.list_proposals(db, status="pending")
    assert len(pending) == 2
    by_kind = {p["kind"]: p for p in pending}
    # pending 提案附当前值用于 diff
    tp = by_kind["thesis_update"]
    assert set(tp["current"]) == {"sell_conditions", "target_weight"}       # diff 只带本次改动字段
    assert tp["current"]["sell_conditions"] == "旧条件" and tp["current"]["target_weight"] is None
    assert tp["field_labels"]["sell_conditions"] == "卖出条件（逻辑破坏）"
    pp = by_kind["policy_update"]
    assert pp["current"]["single_stock_cap"] == pytest.approx(0.10)

    # 采纳逻辑档案提案：写库 + 版本（source=agent, report_name）+ 立即重新评估提醒
    res = svc.accept(db, tp["id"])
    assert res["proposal"]["status"] == "accepted" and res["proposal"]["decided_at"]
    assert res["applied"]["sell_conditions"] == "NBV 连续两年负增长"
    assert res["applied"]["target_weight"] == pytest.approx(0.2)
    assert res["applied"]["buy_reason"] == "低估 + 高股息"          # 未提字段保持不变
    assert res["evaluate"]["created"] >= 1                           # 平安 75% 超限 + 再平衡日 + 除权
    revs = svc.list_revisions(db, code="sh601318")
    assert len(revs) == 2
    assert revs[0]["source"] == "agent" and revs[0]["report_name"] == "report_2026-12-31.md"
    assert revs[0]["changes"]["target_weight"] == pytest.approx(0.2)
    assert revs[0]["changes"]["sell_conditions"] == "NBV 连续两年负增长"
    # 不能重复处理
    with pytest.raises(ValueError, match="已处理"):
        svc.accept(db, tp["id"])
    with pytest.raises(ValueError, match="已处理"):
        svc.reject(db, tp["id"])

    # 拒绝政策提案：不改真源、不写版本，仅记状态与理由
    rej = svc.reject(db, pp["id"], "维持 10% 单票上限，先补债券仓位")
    assert rej["status"] == "rejected" and rej["decision_note"].startswith("维持")
    assert alerts.get_policy(db).single_stock_cap == pytest.approx(0.10)
    assert len([x for x in svc.list_revisions(db) if x["target"] == "policy" and x["source"] == "agent"]) == 0
    assert svc.list_proposals(db, status="pending") == []
    assert len(svc.list_proposals(db, status="rejected")) == 1
    assert len(svc.list_proposals(db, status="all")) == 2
    with pytest.raises(ValueError, match="不存在"):
        svc.accept(db, 99999)

    # 采纳政策提案：stock_target 联动 bond_target，且再评估生效
    r2 = submit_report(db, _report(_valid_meta(proposals=[
        {"kind": "policy_update", "changes": {"stock_target": 0.4, "single_stock_cap": 0.1},
         "rationale": "4 只 × 10% 上限只能承载 40% 股票", "evidence": ["context_2026-12-31.md §1"]}])))
    assert r2["ok"] is True
    p2 = svc.list_proposals(db, status="pending")[0]
    res2 = svc.accept(db, p2["id"])
    assert res2["applied"]["stock_target"] == pytest.approx(0.4) and res2["applied"]["bond_target"] == pytest.approx(0.6)
    pol_rev = [x for x in svc.list_revisions(db) if x["target"] == "policy"][0]
    assert pol_rev["source"] == "agent" and pol_rev["changes"]["stock_target"] == pytest.approx(0.4)
    # 平安单票超限条件变化：目标权重 20% → 上限 max(10%, 2×20%)=40%，平安 75% 仍超限
    alerts_now = alerts.snapshot(db)["alerts"]
    wc = [a for a in alerts_now if a["rule_type"] == "weight_cap"]
    assert wc and wc[0]["facts"]["limit_pct"] == pytest.approx(40.0)

    # 删除逻辑档案也写版本
    alerts.delete_thesis(db, "601318")
    revs = svc.list_revisions(db, code="601318")
    assert revs[0]["changes"] == {"deleted": True} and revs[0]["snapshot"] is None


# ── 待分析任务清单 ──────────────────────────────────────────────────────────────

def test_pending_tasks_from_db_and_reports(db):
    _add_holdings(db, "601318", "601601")
    alerts = _alert_service()
    svc = ProposalService(alerts)
    alerts.evaluate(db)                                    # 待分析任务读取已评估的提醒事件（不自己联网/评估）
    res = pending_tasks(db, alerts, today=TODAY)
    assert res["today"] == "2026-12-31" and res["next_rebalance"] == "2026-12-31"
    types = [t["type"] for t in res["tasks"]]
    assert types.count("alert") == 3                      # 再平衡 + 单票超限 + 除权（未处理）
    assert "rebalance" in types
    assert types.count("thesis_missing") == 2 and types.count("cost_missing") == 2
    assert types.count("review_missing") == 2
    assert "data_gap" in types                            # 尚未录入债券/现金 / 未填成本 / 未填逻辑档案
    assert any(t["type"] == "rebalance" and "今天" in t["title"] for t in res["tasks"])
    assert res["count"] == len(res["tasks"])

    # 提交报告 + 提案后：review_missing 消失，出现 proposal_pending；补齐逻辑档案后 thesis_missing 减少
    submit_report(db, _report(_valid_meta()))
    alerts.upsert_thesis(db, "601318", {"buy_reason": "低估", "sell_conditions": "逻辑破坏"})
    res2 = pending_tasks(db, alerts, today=TODAY)
    types2 = [t["type"] for t in res2["tasks"]]
    assert "review_missing" not in types2 and "review_stale" not in types2
    assert types2.count("thesis_missing") == 1
    assert types2.count("proposal_pending") == 1
    assert any(t["type"] == "proposal_pending" and "2 条" in t["title"] for t in res2["tasks"])

    # 45 天以上没复核 → review_stale
    res3 = pending_tasks(db, alerts, today=date(2027, 3, 1))
    types3 = [t["type"] for t in res3["tasks"]]
    assert "review_stale" in types3
    # 已读/已处理提醒不再算待办（快照的 alert 只保留当前候选里未 acked 的）
    for a in alerts.snapshot(db, today=TODAY)["alerts"]:
        alerts.ack(db, a["id"], "hold", "ok")
    res4 = pending_tasks(db, alerts, today=TODAY)
    assert "alert" not in [t["type"] for t in res4["tasks"]]
    assert "rebalance" in [t["type"] for t in res4["tasks"]]   # 再平衡日任务不是提醒，与 ack 无关


# ── 本地 CLI（JSON 输出；不联网） ───────────────────────────────────────────────

def _run_cli(monkeypatch, capsys, argv):
    from app import cli

    rc = cli.main(argv)
    out = capsys.readouterr().out
    return rc, json.loads(out)


def test_cli_commands(db, monkeypatch, capsys, tmp_path):
    _add_holdings(db, "601318", "601601")
    alerts = _alert_service()
    svc = ProposalService(alerts)
    alerts.upsert_thesis(db, "601318", {"buy_reason": "低估 + 高股息", "target_weight": 0.15})
    from sqlalchemy.orm import sessionmaker as _sm

    Session = _sm(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
    from app import cli

    monkeypatch.setattr(cli, "_db", lambda: Session())
    monkeypatch.setattr(cli, "_alert_service", lambda today, valuation=None: alerts)
    monkeypatch.setattr(cli, "_quote_services", lambda: (object(), object()))

    # evaluate：与界面「立即检查」等价（测试里用 StubValuation，不联网）
    rc, out = _run_cli(monkeypatch, capsys, ["evaluate", "--today", "2026-12-31"])
    assert rc == 0 and out["created"] == 3 and out["candidates"] == 3
    rc, out = _run_cli(monkeypatch, capsys, ["evaluate", "--today", "2026-12-31"])
    assert rc == 0 and out["created"] == 0 and out["updated"] == 0

    rc, out = _run_cli(monkeypatch, capsys, ["pending", "--today", "2026-12-31"])
    assert rc == 0 and out["today"] == "2026-12-31" and out["count"] >= 5
    assert sum(1 for t in out["tasks"] if t["type"] == "alert") == 3

    rc, out = _run_cli(monkeypatch, capsys, ["thesis", "--code", "sh601318"])
    assert rc == 0 and out["code"] == "601318" and out["filled"] is True and out["thesis"]["buy_reason"] == "低估 + 高股息"
    rc, out = _run_cli(monkeypatch, capsys, ["thesis"])
    assert rc == 0 and [t["code"] for t in out["theses"]] == ["601318"]
    rc, out = _run_cli(monkeypatch, capsys, ["thesis", "--code", "601601"])
    assert rc == 0 and out["thesis"] is None and out["filled"] is False

    rc, out = _run_cli(monkeypatch, capsys, ["policy", "--today", "2026-12-31"])
    assert rc == 0 and out["policy"]["stock_target_pct"] == 70.0 and out["next_rebalance"] == "2026-12-31"

    rc, out = _run_cli(monkeypatch, capsys, ["alerts", "--today", "2026-12-31"])
    assert rc == 0 and out["count"] == 3 and out["unread"] == 3
    rc, out = _run_cli(monkeypatch, capsys, ["alerts", "--open", "--today", "2026-12-31"])
    assert rc == 0 and out["count"] == 3

    # report submit：先把报告写到临时文件（默认落盘 report_<date>.md，与源文件名无关）
    src = tmp_path / "draft.md"
    src.write_text(_report(_valid_meta()), encoding="utf-8")
    rc, out = _run_cli(monkeypatch, capsys, ["report", "submit", str(src)])
    assert rc == 0 and out["ok"] is True and out["name"] == "report_2026-12-31.md" and out["proposals_created"] == 2
    # --name 必须是 report_*.md
    rc, out = _run_cli(monkeypatch, capsys, ["report", "submit", str(src), "--name", "draft.md"])
    assert rc == 1 and out["ok"] is False and any("report_" in e for e in out["errors"])

    rc, out = _run_cli(monkeypatch, capsys, ["report", "list"])
    assert rc == 0 and len(out["reports"]) == 1 and out["latest_statuses"]["601318"]["status"] == "watch"
    rc, out = _run_cli(monkeypatch, capsys, ["report", "show", "report_2026-12-31.md"])
    assert rc == 0 and out["name"] == "report_2026-12-31.md"

    rc, out = _run_cli(monkeypatch, capsys, ["proposal", "list", "--status", "pending"])
    assert rc == 0 and out["pending"] == 2 and out["count"] == 2

    # 错误路径：文件不存在 → exit 1 + JSON errors；安全文件名 → exit 1；坏报告名 → exit 2
    rc, out = _run_cli(monkeypatch, capsys, ["report", "submit", "no_such_file.md"])
    assert rc == 1 and out["ok"] is False and "不存在" in out["errors"][0]
    bad = tmp_path / "bad.md"
    bad.write_text(_report({"date": "2026-12-31", "model": "x", "thesis_status": {}}), encoding="utf-8")
    rc, out = _run_cli(monkeypatch, capsys, ["report", "submit", str(bad)])
    assert rc == 1 and out["ok"] is False and any("601318" in e for e in out["errors"])
    rc, out = _run_cli(monkeypatch, capsys, ["report", "show", "context_2026-12-31.md"])
    assert rc == 2 and out["ok"] is False and "error" in out
    rc, out = _run_cli(monkeypatch, capsys, ["thesis", "--code", "not a code!!"])
    assert rc == 2 and out["ok"] is False


def test_cli_help_and_report_submit_file_option(tmp_path, capsys):
    from app import cli

    parser = cli.build_parser()
    help_text = parser.format_help()
    for token in ["evaluate", "pending", "snapshot", "thesis", "policy", "alerts", "dividends", "kline-stats", "context", "report", "proposal"]:
        assert token in help_text, token
    with pytest.raises(SystemExit) as ei:
        cli.main(["--help"])
    assert ei.value.code == 0
    sub = cli.build_parser().parse_args(["report", "submit", "x.md", "--name", "report_custom.md"])
    assert sub.report_cmd == "submit" and sub.name == "report_custom.md"


# ── Skill / 文档契约（文件存在且关键约束在） ─────────────────────────────────────

def test_skill_and_agents_docs_exist_and_cover_contract():
    skill_dir = PROJECT_ROOT / ".claude" / "skills" / "holdings-review"
    skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert skill.startswith("---") and "name: holdings-review" in skill and "description:" in skill
    for token in ["python -m app.cli pending", "python -m app.cli context --out", "report submit", "thesis_status",
                  "intact", "watch", "broken", "unknown", "proposals", "只读真源", "不构成投资建议", "再平衡清单"]:
        assert token in skill, token
    for rel in ["references/report_schema.md", "references/roles/researcher.md", "references/roles/critic.md",
                "references/roles/judge.md", "references/roles/quarterly.md"]:
        p = skill_dir / rel
        assert p.exists() and p.read_text(encoding="utf-8").strip(), rel
    schema = (skill_dir / "references" / "report_schema.md").read_text(encoding="utf-8")
    for token in ["thesis_update", "policy_update", "rationale", "evidence", "stock_target", "single_stock_cap"]:
        assert token in schema, token
    agents = (PROJECT_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for token in ["holdings-review", "python -m app.cli report submit", "只读真源", "AGENTS"]:
        assert token in agents, token


def test_http_proposals_pending_revisions_flow(tmp_path, monkeypatch):
    """HTTP 闭环：待分析任务 → 提交报告（服务层，等同 CLI）→ 提案列表 → 采纳/拒绝 → 版本历史 → pending 更新。"""
    import sys

    import pandas as pd

    db_url = "sqlite:///" + str((tmp_path / "proposals_http.db").resolve()).replace("\\", "/")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SKIP_AI_API", "1")
    monkeypatch.chdir(PROJECT_ROOT)
    for key in list(sys.modules):
        if key != "app" and key.startswith("app."):
            sys.modules.pop(key, None)
    from app.config import get_settings

    get_settings.cache_clear()

    class FakeMarket:
        def fetch_history_with_source(self, code, start, end):
            d = pd.DataFrame({"日期": pd.to_datetime(["2026-12-01", "2026-12-15", "2026-12-29"]),
                              "开盘": [10.0, 10.0, 10.0], "最高": [10.0, 10.0, 10.0], "最低": [10.0, 10.0, 10.0],
                              "收盘": [10.0, 10.0, 10.0], "成交量": 1.0})
            return d, "测试前复权"

    from fastapi.testclient import TestClient

    from app.main import alert_service, analysis_service, app, holdings_service, valuation_service

    monkeypatch.setattr(analysis_service, "_maintenance_loop", lambda: None)
    monkeypatch.setattr(valuation_service, "market", FakeMarket())
    monkeypatch.setattr(valuation_service, "quote_provider", None)
    monkeypatch.setattr(holdings_service, "quote_provider", None)
    monkeypatch.setattr(alert_service, "calendar", [date(2026, 12, 31)])
    monkeypatch.setattr(alert_service, "_dividend_events",
                        {"601318": [{"ex_date": date(2027, 1, 5), "cash_per_share": 1.5, "bonus_per_share": 0.0}]})
    monkeypatch.setattr(alert_service, "_today_fn", lambda: date(2026, 12, 31))
    with TestClient(app) as client:
        for code, name, shares in [("601318", "中国平安", 7500), ("601601", "中国太保", 2500)]:
            r = client.post("/api/holdings", json={"code": code, "name": name, "shares": shares, "buy_date": "2026-12-01"})
            assert r.status_code == 200, r.text
        assert client.put("/api/theses/601318", json={"buy_reason": "低估 + 高股息"}).status_code == 200
        assert client.post("/api/alerts/evaluate").json()["created"] == 3

        r = client.get("/api/analysis/pending")
        body = r.json()
        assert r.status_code == 200 and body["today"] == "2026-12-31"
        types = [t["type"] for t in body["tasks"]]
        assert types.count("alert") == 3 and "rebalance" in types
        assert types.count("thesis_missing") == 1 and types.count("cost_missing") == 2

        # 提交报告（agent 通过 CLI report submit → 同一服务函数）
        from app.database import SessionLocal
        from app.services.proposals import submit_report as submit

        s = SessionLocal()
        try:
            sub = submit(s, _report(_valid_meta()))
        finally:
            s.close()
        assert sub["ok"] is True

        r = client.get("/api/proposals?status=pending")
        assert r.status_code == 200 and r.json()["pending"] == 2 and r.json()["count"] == 2
        by_kind = {p["kind"]: p for p in r.json()["proposals"]}
        assert by_kind["thesis_update"]["current"]["sell_conditions"] is None
        assert by_kind["policy_update"]["current"]["single_stock_cap"] == pytest.approx(0.10)

        # 采纳逻辑档案提案
        r = client.post(f"/api/proposals/{by_kind['thesis_update']['id']}/accept")
        assert r.status_code == 200, r.text
        res = r.json()
        assert res["proposal"]["status"] == "accepted" and res["applied"]["target_weight"] == pytest.approx(0.2)
        assert res["evaluate"]["created"] + res["evaluate"]["updated"] >= 1
        theses = client.get("/api/theses").json()
        t = [x for x in theses if x["code"] == "601318"][0]
        assert t["buy_reason"] == "低估 + 高股息" and t["sell_conditions"] == "NBV 连续两年负增长"
        # 已处理的不能再处理
        assert client.post(f"/api/proposals/{by_kind['thesis_update']['id']}/accept").status_code == 400
        assert client.post("/api/proposals/99999/accept").status_code == 404

        # 拒绝政策提案
        r = client.post(f"/api/proposals/{by_kind['policy_update']['id']}/reject", json={"note": "先补债券仓位"})
        assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["decision_note"] == "先补债券仓位"
        assert client.get("/api/policy").json()["single_stock_cap_pct"] == pytest.approx(10.0)
        assert client.post("/api/proposals/99999/reject", json={"note": None}).status_code == 404

        # 版本历史（手动 + agent）
        r = client.get("/api/revisions?code=601318")
        revs = r.json()["revisions"]
        assert r.status_code == 200 and [x["source"] for x in revs] == ["agent", "manual"]
        assert revs[0]["report_name"] == "report_2026-12-31.md"
        assert revs[0]["changes"]["sell_conditions"] == "NBV 连续两年负增长"
        assert client.get("/api/revisions?limit=0").status_code == 422

        # pending 任务更新：不再有 review_missing / proposal_pending；报告已出现在列表
        body2 = client.get("/api/analysis/pending").json()
        types2 = [x["type"] for x in body2["tasks"]]
        assert "review_missing" not in types2 and "proposal_pending" not in types2
        assert types2.count("thesis_missing") == 1
        reps = client.get("/api/analysis/reports").json()
        assert reps["latest_statuses"]["601318"]["status"] == "watch"
    from app.config import get_settings as live_settings

    live_settings.cache_clear()


def test_context_and_prompt_reference_skill_and_cli():
    prompt = ha.build_agent_prompt("2026-12-31", "data/analysis/report_2026-12-31.md")
    for token in [".claude/skills/holdings-review/SKILL.md", "python -m app.cli report submit", "proposals", "rationale"]:
        assert token in prompt, token
    from tests.test_holdings_analysis import _base_snap

    snap = _base_snap()
    policy = {"stock_target": 0.70, "bond_target": 0.30, "stock_target_pct": 70.0, "bond_target_pct": 30.0,
              "single_stock_cap": 0.10, "single_stock_cap_pct": 10.0, "single_stock_cap_multiple": 2.0,
              "rebalance_rule": "quarterly_last_trading_day", "ex_dividend_lookahead_days": 14}
    ctx = ha.build_context(snapshot=snap, alert_snapshot={"policy": policy, "next_rebalance": "2026-12-31", "warnings": [], "alerts": []},
                           theses=[], dividend_events={}, today=TODAY)
    oc = ctx["output_contract"]
    assert oc["submit_command"] == "python -m app.cli report submit data/analysis/report_2026-12-31.md"
    assert oc["front_matter"]["task"] == "review" and oc["front_matter"]["proposals"] == []
    assert oc["proposal_example"]["kind"] == "thesis_update" and oc["proposal_example"]["rationale"]
    md = ha.render_context_markdown(ctx)
    assert ".claude/skills/holdings-review/SKILL.md" in md and "python -m app.cli report submit" in md
