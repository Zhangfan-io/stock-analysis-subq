# -*- coding: utf-8 -*-
"""行业先判分析任务：分组计划 / 提交校验门 / 锁盘 / 机械对比 / CLI。"""
from __future__ import annotations

import copy
import json

import pytest

from app.services import analysis_tasks as tasks


def _stocks(bank=9, coal=3, steel=2):
    out = []
    for i in range(bank):
        out.append({"code": f"6000{i:02d}", "name": f"银行{i}", "industry": "银行"})
    for i in range(coal):
        out.append({"code": f"6010{i:02d}", "name": f"煤炭{i}", "industry": "煤炭"})
    for i in range(steel):
        out.append({"code": f"6020{i:02d}", "name": f"钢铁{i}", "industry": "钢铁"})
    return out


def _plan(**kw):
    return tasks.create_task_plan(
        title=kw.pop("title", "12-31 测试清单 · 行业先判"),
        scope="stock",
        stocks=kw.pop("stocks", _stocks()),
        rule={"id": 1, "name": "默认数据约束对抗分析", "version": "v1.0.0"},
        flow={"id": "industry_first", "params": kw.pop("params", {})},
        list_meta={"id": 1, "name": "测试清单"},
        as_of="2026-12-31",
        **kw,
    )


def _payload(task, *, bank_scores=None, coal_verdict="中性"):
    """构造一份合法提交（银行 看好 2 对话 5 只；煤炭 中性 1 对话 2 只；钢铁 回避跳过）。"""
    bank_scores = bank_scores or [82, 80, 78, 76, 75]
    p = {"task_id": task["task_id"]}
    bank_stocks = [s["code"] for s in next(x for x in task["plan"]["industries"] if x["industry"] == "银行")["stocks"]]
    coal_stocks = [s["code"] for s in next(x for x in task["plan"]["industries"] if x["industry"] == "煤炭")["stocks"]]
    steel_stocks = [s["code"] for s in next(x for x in task["plan"]["industries"] if x["industry"] == "钢铁")["stocks"]]
    p["industry_results"] = [
        {"industry": "银行", "verdict": "看好", "score": 82, "rationale": "ROE 与股息匹配", "risks": "资产质量", "slots": 2,
         "selected_codes": bank_stocks[:5], "status": "judged"},
        {"industry": "煤炭", "verdict": coal_verdict, "score": 61 if coal_verdict == "中性" else 35,
         "rationale": "煤价周期", "risks": "价格回落",
         "slots": 1 if coal_verdict == "中性" else 0,
         "selected_codes": coal_stocks[:2] if coal_verdict == "中性" else [],
         "status": "judged" if coal_verdict == "中性" else "skipped",
         "skip_reason": "" if coal_verdict == "中性" else "行业判断回避"},
        {"industry": "钢铁", "verdict": "回避", "score": 30, "rationale": "需求弱", "risks": "亏损",
         "slots": 0, "selected_codes": [], "status": "skipped", "skip_reason": "行业判断回避"},
    ]
    p["dialogs"] = [
        {"dialog_id": "ind_bank", "kind": "industry", "industry": "银行", "title": "银行 · 行业选优", "codes": [], "report_markdown": "# 银行行业选优\n看好"},
        {"dialog_id": "ind_coal", "kind": "industry", "industry": "煤炭", "title": "煤炭 · 行业选优", "codes": [], "report_markdown": "# 煤炭行业选优"},
        {"dialog_id": "ind_steel", "kind": "industry", "industry": "钢铁", "title": "钢铁 · 行业选优", "codes": [], "report_markdown": "# 钢铁行业选优"},
        {"dialog_id": "d_bank_1", "kind": "judgment", "industry": "银行", "title": "银行 · 判定 1", "codes": bank_stocks[:3], "report_markdown": "# 银行判定 1"},
        {"dialog_id": "d_bank_2", "kind": "judgment", "industry": "银行", "title": "银行 · 判定 2", "codes": bank_stocks[3:5], "report_markdown": "# 银行判定 2"},
    ]
    sv = []
    verdicts = []
    for i, code in enumerate(bank_stocks):
        if i < 5:
            sv.append({"code": code, "status": "已判定", "verdict": "keep" if i < 4 else "watch", "score": bank_scores[i],
                       "one_line": f"银行{i} 一句话", "dialog_id": "d_bank_1" if i < 3 else "d_bank_2"})
        else:
            sv.append({"code": code, "status": "未入选", "verdict": "", "score": None, "one_line": ""})
    if coal_verdict == "中性":
        p["dialogs"].append({"dialog_id": "d_coal_1", "kind": "judgment", "industry": "煤炭", "title": "煤炭 · 判定 1",
                             "codes": coal_stocks[:2], "report_markdown": "# 煤炭判定"})
        for i, code in enumerate(coal_stocks):
            if i < 2:
                v = "watch"
                sv.append({"code": code, "status": "已判定", "verdict": v, "score": 60 - i * 2, "one_line": f"煤炭{i} 一句话", "dialog_id": "d_coal_1"})
            else:
                sv.append({"code": code, "status": "未入选", "verdict": "", "score": None, "one_line": ""})
    else:
        for i, code in enumerate(coal_stocks):
            sv.append({"code": code, "status": "行业跳过" if i == 0 else "未入选", "verdict": "", "score": None, "one_line": ""})
    for code in steel_stocks:
        sv.append({"code": code, "status": "行业跳过", "verdict": "", "score": None, "one_line": ""})
    p["stock_verdicts"] = sv
    p["dialogs"][0]["codes"] = bank_stocks
    p["dialogs"][1]["codes"] = coal_stocks
    p["dialogs"][2]["codes"] = steel_stocks
    return p


def test_plan_groups_by_industry_and_defaults():
    t = _plan()
    assert t["status"] == "planned" and t["task_id"]
    inds = {x["industry"]: x for x in t["plan"]["industries"]}
    assert set(inds) == {"银行", "煤炭", "钢铁"}
    assert inds["银行"]["count"] == 9 and inds["银行"]["max_judgment_dialogs"] == 2
    assert inds["银行"]["max_judgment_stocks"] == 6
    assert t["flow"]["params"]["per_dialog_default"] == 2
    assert t["flow"]["params"]["per_dialog_max"] == 3
    assert tasks.list_tasks()[0]["task_id"] == t["task_id"]
    # 单对话上限最多 3
    with pytest.raises(ValueError):
        _plan(params={"per_dialog_max": 4})


def test_submit_lock_and_validation_gate():
    t = _plan()
    p = _payload(t)
    locked = tasks.submit_task(p)
    assert locked["status"] == "locked" and locked["locked_at"] and len(locked["locked_hash"]) == 64
    s = locked["summary"]
    assert s["judged"] == 7 and s["skipped"] == 2 and s["unselected"] == 5
    assert s["industry_skipped"] == 1 and s["verdict_counts"] == {"keep": 4, "watch": 3}
    assert s["avg_score"] == round((82 + 80 + 78 + 76 + 75 + 60 + 58) / 7, 2)
    # 锁定后不能覆盖
    with pytest.raises(ValueError, match="已锁定"):
        tasks.submit_task(p)
    # 已锁定任务不能删除
    with pytest.raises(ValueError, match="不能删除"):
        tasks.delete_task(t["task_id"])

    # 单对话 4 只（超上限 3）被拒
    t2 = _plan(task_id="t_bad_size")
    p2 = _payload(t2)
    p2["dialogs"][3]["codes"] = [s["code"] for s in next(x for x in t2["plan"]["industries"] if x["industry"] == "银行")["stocks"][:4]]
    with pytest.raises(ValueError, match="1–3 只"):
        tasks.submit_task(p2)
    # 缺行业结果被拒
    t3 = _plan(task_id="t_bad_missing")
    p3 = _payload(t3)
    p3["industry_results"] = p3["industry_results"][:2]
    with pytest.raises(ValueError, match="缺少行业结果"):
        tasks.submit_task(p3)
    # 回避行业仍开判定对话被拒
    t4 = _plan(task_id="t_bad_skip")
    p4 = _payload(t4)
    p4["industry_results"][2]["selected_codes"] = [s["code"] for s in next(x for x in t4["plan"]["industries"] if x["industry"] == "钢铁")["stocks"]]
    p4["dialogs"].append({"dialog_id": "d_steel", "kind": "judgment", "industry": "钢铁", "codes": p4["industry_results"][2]["selected_codes"][:1]})
    with pytest.raises(ValueError):
        tasks.submit_task(p4)
    # 未入选/跳过不得进入判定对话（状态必须为已判定）
    t5 = _plan(task_id="t_bad_status")
    p5 = _payload(t5)
    for row in p5["stock_verdicts"]:
        if row["code"] == p5["dialogs"][3]["codes"][0]:
            row["status"] = "未入选"
    with pytest.raises(ValueError, match="状态不是 已判定"):
        tasks.submit_task(p5)


def test_quota_industry_skip_and_compare():
    a = tasks.submit_task(_payload(_plan(task_id="cmp_a")))
    t_b = _plan(task_id="cmp_b")
    # B 任务：煤炭改为回避（跳过），银行分数整体 +2/+3，且银行只保留 1 个对话（4 只）
    pb = _payload(t_b, bank_scores=[84, 82, 80, 79, 78], coal_verdict="回避")
    # 银行调成一个对话 3 只 + 另一个对话 1 只仍然 2 个对话；为了与 A 对比，保持 5 只不变即可
    b = tasks.submit_task(pb)
    # 比较未锁定任务被拒
    c = _plan(task_id="cmp_c")
    with pytest.raises(ValueError):
        tasks.compare_tasks(a["task_id"], c["task_id"])
    cmp_ = tasks.compare_tasks(a["task_id"], b["task_id"])
    assert cmp_["common_count"] == 14 and cmp_["only_a"] == [] and cmp_["only_b"] == []
    # 共同且双方都“已判定”的只有银行 5 只
    assert cmp_["compared_count"] == 5
    assert cmp_["avg_score_a"] == 78.2 and cmp_["avg_score_b"] == 80.6
    assert cmp_["avg_delta"] == 2.4 and cmp_["up"] == 5
    assert cmp_["verdict_changed"] == 0
    rows = {r["code"]: r for r in cmp_["rows"]}
    first_bank = sorted(rows)[0]
    assert rows[first_bank]["delta"] == 2.0
    # 跳过不计 0 分：煤炭在 B 中跳过，不会进入 compared_count / 平均分
    coal_codes = [s["code"] for s in next(x for x in t_b["plan"]["industries"] if x["industry"] == "煤炭")["stocks"]]
    assert rows[coal_codes[0]]["status_b"] == "行业跳过" and rows[coal_codes[0]]["delta"] is None
    by_ind = {x["industry"]: x for x in cmp_["by_industry"]}
    assert by_ind["银行"]["n"] == 5 and by_ind["银行"]["avg_delta"] == 2.4
    assert "煤炭" not in by_ind


def test_cli_task_commands(tmp_path, capsys):
    from app import cli

    t = _plan(task_id="cli_task")
    p = _payload(t)
    f = tmp_path / "task_submit.json"
    f.write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")
    rc = cli.main(["task", "submit", str(f)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["status"] == "locked" and out["task_id"] == "cli_task"
    rc = cli.main(["task", "show", "cli_task"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["summary"]["judged"] == 7
    rc = cli.main(["task", "list"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["tasks"][0]["task_id"] == "cli_task"
    rc = cli.main(["task", "show", "missing_task"])
    assert rc == 2


def test_rules_standards_cards_and_contexts_services(tmp_path):
    from app.services import analysis_meta as meta

    data = meta.unified_rules([
        {"id": 1, "version": "v1.0.0", "name": "默认数据约束对抗分析", "status": "active", "is_active": True, "template": "t"},
        {"id": 2, "version": "v9.9", "name": "我的规则", "status": "draft", "is_active": False, "template": "t"},
    ])
    by_name = {r["name"]: r for r in data["rules"]}
    assert by_name["默认数据约束对抗分析"]["is_standard"] is True and by_name["默认数据约束对抗分析"]["readonly"] is True
    assert by_name["默认数据约束对抗分析"]["purpose"] == "backtest"
    assert by_name["我的规则"]["kind"] == "custom" and by_name["我的规则"]["readonly"] is False
    assert by_name["行业选优 · 先判定"]["scope"] == "selection" and by_name["行业选优 · 先判定"]["purpose"] == "live"
    assert by_name["持仓复核（holdings-review）"]["is_standard"] is True and by_name["持仓复核（holdings-review）"]["purpose"] == "live"
    custom_live = meta.unified_rules([{"id": 3, "version": "v9", "name": "当下规则", "purpose": "live", "template": "t"}])
    assert {r["name"]: r for r in custom_live["rules"]}["当下规则"]["purpose"] == "live"
    std = meta.standards_payload()
    assert {d["std_key"] for d in std["docs"]} == {"policy", "method", "protocol", "readme"}
    assert std["versions"]["policy"]["status"] == "pending_user_signature"
    cards = meta.decision_cards()
    assert len(cards) >= 10 and meta.decision_card("601318")["action"] == "HOLD"
    # 上下文：隔离目录里自己写 md/json，列表按日期倒序，读取含 markdown/json
    d = meta.analysis_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "context_2026-12-30.md").write_text("# ctx\n", encoding="utf-8")
    (d / "context_2026-12-30.json").write_text('{"items": 1}', encoding="utf-8")
    (d / "context_2026-12-31.md").write_text("# ctx2\n", encoding="utf-8")
    (d / "report_2026-12-30.md").write_text("---\n{\"date\":\"2026-12-30\"}\n---\n见 context_2026-12-30\n", encoding="utf-8")
    ctxs = meta.list_contexts()
    assert [c["date"] for c in ctxs] == ["2026-12-31", "2026-12-30"]
    c30 = next(c for c in ctxs if c["date"] == "2026-12-30")
    assert c30["has_md"] and c30["has_json"] and c30["used_by"] == ["report_2026-12-30.md"]
    detail = meta.read_context("2026-12-30")
    assert detail["markdown"].startswith("# ctx") and detail["json"] == {"items": 1}
    with pytest.raises(ValueError):
        meta.read_context("../x")
