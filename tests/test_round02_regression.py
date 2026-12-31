# -*- coding: utf-8 -*-
"""round_02 回归测试：R01–R14 + 标准/契约/决策卡公式校验。

- 数据来自 standards/fixtures/round02_fixtures.json（由 standards/scripts/build_fixtures.py 从只读快照生成）。
- 标 @pytest.mark.xfail 的用例 = 已知的系统性口径/代码 bug（尚未修，见 METHOD.md §10 backlog）：
  它们描述"修好后应成立"的断言；修好代码/数据后会 XPASS，提醒移除 xfail。
- 运行：Stock_analysis_subq/.venv/Scripts/python.exe -m pytest tests/test_round02_regression.py -q --tb=short -p no:cacheprovider
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STANDARDS = PROJECT_ROOT / "standards"
FIX_PATH = STANDARDS / "fixtures" / "round02_fixtures.json"
FIX = json.loads(FIX_PATH.read_text(encoding="utf-8"))
EVIDENCE_RULES_PATH = PROJECT_ROOT.parent / "a-share-value-screen" / "scripts" / "evidence_rules.py"
PILOT = PROJECT_ROOT.parent / "a-share-value-screen" / "output" / "round_02_pilot_2026-12-30"
PRED_PATH = PILOT / "predictions_2026-12-30.json"

# 依赖同级目录 ../a-share-value-screen 的用例：目录/文件缺失时跳过，存在时照常执行。
requires_evidence_rules = pytest.mark.skipif(
    not EVIDENCE_RULES_PATH.exists(),
    reason="需要同级项目 ../a-share-value-screen/scripts/evidence_rules.py",
)
requires_pilot_data = pytest.mark.skipif(
    not PRED_PATH.exists(),
    reason="需要同级项目 ../a-share-value-screen 的 round_02 试点产物",
)


def _load_validate():
    spec = importlib.util.spec_from_file_location("round02_validate", STANDARDS / "scripts" / "validate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


validate = _load_validate()


def _load_evidence_rules():
    spec = importlib.util.spec_from_file_location("evidence_rules", EVIDENCE_RULES_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


RULES = _load_evidence_rules() if EVIDENCE_RULES_PATH.exists() else None


# ── 标准文件 / 版本 / 变更流程 ───────────────────────────────────────────────

def test_standards_files_exist():
    for rel in ["README.md", "POLICY.md", "METHOD.md", "PROTOCOL.md", "VERSIONS.json",
                "changelog/POLICY.md", "changelog/METHOD.md", "changelog/PROTOCOL.md",
                "schemas/decision_card.schema.json", "schemas/prediction_ledger.schema.json",
                "schemas/report_frontmatter.schema.json", "schemas/round_manifest.schema.json",
                "templates/brief_blind.md", "templates/brief_contrast.md", "templates/decision_card.md",
                "scripts/validate.py", "scripts/build_fixtures.py",
                "rounds/2026-12-30/manifest.json", "fixtures/round02_fixtures.json"]:
        assert (STANDARDS / rel).exists(), f"缺少 standards/{rel}"


def test_versions_and_policy_pending_signature():
    v = json.loads((STANDARDS / "VERSIONS.json").read_text(encoding="utf-8"))
    assert v["method"]["version"] == "0.3.0" and v["method"]["status"] == "active"
    assert v["protocol"]["version"] == "0.2.0" and v["protocol"]["status"] == "active"
    # POLICY 未签字前必须是 draft；AI 不得自行改为 active
    assert v["policy"]["version"].endswith("-draft")
    assert v["policy"]["status"] == "pending_user_signature"
    policy = (STANDARDS / "POLICY.md").read_text(encoding="utf-8")
    for q in ["P1", "P2", "P3", "P4", "P5", "P6", "P7"]:
        assert q in policy, f"POLICY.md 缺少待拍板问题 {q}"
    assert "未签字" in policy
    assert "v0.3.0" in (STANDARDS / "METHOD.md").read_text(encoding="utf-8")
    assert "v0.2.0" in (STANDARDS / "PROTOCOL.md").read_text(encoding="utf-8")


def test_manifest_matches_versions():
    m = json.loads((STANDARDS / "rounds" / "2026-12-30" / "manifest.json").read_text(encoding="utf-8"))
    assert m["round_id"] == "round_02_pilot_2026-12-30"
    assert m["versions"]["method_version"] == "0.2.0"  # pilot 轮锁定版本（历史）
    assert m["versions"]["protocol_version"] == "0.1.0"  # pilot 轮锁定版本（历史）
    assert m["versions"]["policy_version"].endswith("-draft")
    assert m["status"] in ("retro-stamped", "locked", "published")
    assert len(m["data_snapshot"]["sha256"]) == 64
    assert len(m["lock"]["sha256"]) == 64


# ── R01–R05：股息 / 派息率 / 一致预期口径 ─────────────────────────────────────

def test_r01_new_industry_ttm_dividend_not_double_counted():
    d = FIX["r01_new_industry_300832"]
    assert d["fy2025_cash_per_share"] == pytest.approx(1.20)
    assert d["has_2026h1_row"] is False, "fhps_2026h1 没有 300832；3.90% 是把同一笔 1.20 当成两次派息"
    assert d["expected_ttm_dps"] == pytest.approx(1.20)
    assert d["expected_yield_pct"] == pytest.approx(1.95, abs=0.02)
    assert d["old_report_div_pct"] - d["expected_yield_pct"] > 1.5


def test_r02_pingan_payout_uses_fiscal_year_total():
    d = FIX["r02_pingan_601318"]
    assert d["fy2025_interim_dps"] + d["fy2025_final_dps"] == pytest.approx(d["fy2025_dps"])
    assert d["expected_payout_pct"] == pytest.approx(d["fy2025_dividend_total_yi"] / d["fy2025_net_profit_yi"] * 100, abs=0.05)
    assert 36.0 <= d["expected_payout_pct"] <= 36.8
    assert d["old_payout_pct"] == pytest.approx(20.0)  # 旧口径只算年度末期 1.75
    assert d["expected_payout_pct"] - d["old_payout_pct"] > 15


def test_r03_diantou_payout_includes_interim_and_yield():
    d = FIX["r03_diantou_002128"]
    assert d["fy2025_total_dps"] == pytest.approx(1.30)
    assert 53.0 <= d["expected_payout_pct"] <= 55.0
    assert d["static_old_yield_pct"] == pytest.approx(3.77, abs=0.02)
    assert d["correct_fy2025_yield_pct"] == pytest.approx(4.91, abs=0.03)
    assert d["old_payout_pct"] == pytest.approx(34.3, abs=0.1)


def test_r04_diantou_consensus_small_n_and_stale_estimate():
    d = FIX["r04_diantou_consensus"]
    assert d["em_n"] == 2
    assert d["em_mean_2026"] == pytest.approx(3.02, abs=0.01)  # (3.44 + 2.60) / 2
    assert d["kaiyuan_eps2026"] == pytest.approx(3.44)
    assert d["guosheng_eps2026"] == pytest.approx(2.60)
    assert d["expected_implied_pe26_kaiyuan"] == pytest.approx(7.70, abs=0.05)
    # 国盛 2.60 × 31.26 = 81.3 亿 <= 9M 已实现 76.85 + 不到 Q3 单季的一半 → 明显滞后/未更新
    assert d["guosheng_implied_np_yi"] - d["np_9m_2026_yi"] < 0.5 * d["q3_single_np_2026_yi"]


def test_r05_chengdu_yield_must_be_normalized():
    d = FIX["r05_chengdu_601838"]
    assert d["ttm_sum_yield_pct"] == pytest.approx(6.44, abs=0.02)  # 旧口径（错误相加）
    assert 30.0 <= d["fy2025_payout_pct_reported"] <= 30.1
    assert d["normalized_dps"] == pytest.approx(0.96)
    assert 4.1 <= d["normalized_yield_pct"] <= 4.8
    assert d["ttm_sum_yield_pct"] - d["normalized_yield_pct"] > 1.5


# ── R06–R07：组合再平衡代码（xfail = 已知 bug） ───────────────────────────────

def _alerts_snapshot():
    a = FIX["r06_r07_alerts"]
    items = [{"code": h["code"], "name": h["name"], "currency": h["currency"], "shares": h["shares"],
              "price": h["price"], "market_value_cny": h["market_value_cny"], "asset_class": "stock"}
             for h in a["holdings"]]
    snap = {"items": items, "summary": {"total_assets": sum(h["market_value_cny"] for h in a["holdings"]), "cash": 0.0},
            "fx": {"HKDCNY": a["fx_hkd_cny"]}, "account": {"cash": 0.0}}
    policy = {"stock_target": 0.7, "bond_target": 0.3, "single_stock_cap": 0.1, "single_stock_cap_multiple": 2.0}
    return snap, policy


def test_r06_hk_board_lot_rounding():
    from app.services.alerts import build_rebalance_plan
    snap, policy = _alerts_snapshot()
    plan = build_rebalance_plan(snap, policy, {})
    lots = FIX["r06_r07_alerts"]["board_lots"]
    for row in plan["rows"]:
        if row["code"] in lots:
            assert row["order_shares"] % lots[row["code"]] == 0, f"{row['code']} 参考股数 {row['order_shares']} 不是 {lots[row['code']]} 的整数倍"
    # 02601 的差额不足一手（200 股 ≈ ¥4,670 > ¥3,123）→ 应为 0 并提示"不足一手"
    assert FIX["r06_r07_alerts"]["expected_lot_rounded_order_shares"]["02601.HK"] == 0
    assert FIX["r06_r07_alerts"]["expected_lot_rounded_order_shares"]["02628.HK"] == 2000


def test_r07_cap_definition_consistent():
    from app.services.alerts import target_weights
    snap, policy = _alerts_snapshot()
    weights = target_weights(snap["items"], policy, {})
    total_target = sum(w["target"] for w in weights.values())
    assert total_target == pytest.approx(policy["stock_target"], abs=1e-6), f"目标合计 {total_target:.2f} != 股票目标 {policy['stock_target']}"


# ── R08–R10：数据卫生（xfail = 数据/脚本尚待修） ──────────────────────────────

@requires_evidence_rules
def test_r08_fetch_failure_is_unknown_not_zero_coverage():
    # 规则（evidence_rules，供 16/18 脚本调用）：取数失败 → UNKNOWN，不得写成 0 覆盖
    assert RULES.coverage_status(False) == "UNKNOWN" and RULES.coverage_status(True) == "OK"
    assert RULES.research_institution_count(0, False) is None
    assert RULES.research_institution_count(0, True) == 0          # 真·无覆盖才是 0
    assert RULES.research_institution_count(3, True) == 3
    assert RULES.research_report_count(5, False) is None
    # 16/18 脚本已接入规则（源码契约）
    s16 = (PROJECT_ROOT.parent / "a-share-value-screen" / "scripts" / "16_fetch_strict_evidence.py").read_text(encoding="utf-8")
    s18 = (PROJECT_ROOT.parent / "a-share-value-screen" / "scripts" / "18_merge_strict.py").read_text(encoding="utf-8")
    assert "from evidence_rules import" in s16 and "research_coverage_status" in s16
    assert "from evidence_rules import" in s18 and 'else "UNKNOWN"' in s18
    # 历史 fixture 记录了旧口径（吉林高速 KeyError → 0），保留作证据
    assert FIX["r08_jilin_601518"]["research_ok"] is False


@requires_evidence_rules
def test_r09_news_risk_hits_are_company_specific_and_no_commentary():
    fps = FIX["r09_news_false_positives"]
    assert len(fps) >= 5
    # 5 条历史误报全部应被证据规则拒绝
    for fp in fps:
        assert RULES.is_company_specific_news(fp["title"], "", fp["name"], fp["code"]) is False, f"误报未被过滤: {fp['title']}"
    # 正常的公司特定风险/公告应保留
    assert RULES.is_company_specific_news("中国平安因信息披露违法违规被证监会立案", "", "中国平安", "601318") is True
    assert RULES.is_company_specific_news("成都银行：关于2026年中期利润分配方案的公告", "", "成都银行", "601838") is True
    # R17：股评 / 雪球 / 论坛 / 评论区 / 自媒体观点一律不采信（即使标题带公司名）
    commentary = [
        ("雪球网友：中国平安即将暴涨", "中国平安", "601318"),
        ("股评：中国平安 2026 年目标价 120 元", "中国平安", "601318"),
        ("股吧论坛热议：成都银行要起飞了", "成都银行", "601838"),
        ("大V自媒体：宁德时代被严重低估", "宁德时代", "300750"),
        ("评论区一边倒看好中国海油", "中国海油", "600938"),
    ]
    for title, name, code in commentary:
        assert RULES.is_company_specific_news(title, "网友评论内容", name, code) is False, f"评论类稿件未被拒绝: {title}"


@requires_evidence_rules
def test_r12_action_rank_monotonic_rule():
    # 规则：keep 永远排在 watch 前（同动作内按分数降序）
    assert RULES.action_sort_key("keep", 72.6) < RULES.action_sort_key("watch", 81.1)
    assert RULES.action_sort_key("watch", 99.0) < RULES.action_sort_key("reject", 100.0)
    assert RULES.action_sort_key("keep", 80.0) < RULES.action_sort_key("keep", 79.0)
    s18 = (PROJECT_ROOT.parent / "a-share-value-screen" / "scripts" / "18_merge_strict.py").read_text(encoding="utf-8")
    assert "action_sort_key" in s18 and "_action_ord" in s18
    # 历史快照记录（旧 round_01 曾 watch 81.1 排在 keep 72.6 前）保留在 fixtures 里
    assert FIX["r12_monotonicity"]["max_nonkeep_final"] > FIX["r12_monotonicity"]["min_keep_final"]


def test_r10_foreign_ratio_is_split_not_merged():
    d = FIX["r10_foreign_aluminum_601600"]
    assert d["h_share_nominee_pct"] + d["northbound_a_pct"] == pytest.approx(d["foreign_ratio_sum"], abs=0.01)
    assert d["h_share_nominee_pct"] > 20 and d["northbound_a_pct"] < 10
    # H 股代理人（22.95%）不得称"北向/外资增持"；报告必须拆开
    names = d["top10_names"] or []
    assert any("代理人" in (n or "") for n in names)


# ── R11–R14：表述 / 单调性 / 年报覆盖 / 分红表 ────────────────────────────────

def test_r11_coverage_gate_effect_counts():
    d = FIX["r11_coverage_summary"]
    assert d["low_cov_n"] == 36 and d["low_cov_strict_keep"] == 0
    assert d["low_cov_coarse_keep"] == 19
    assert d["low_cov_coarse_keep_to_watch"] == 18 and d["low_cov_coarse_keep_to_reject"] == 1
    assert d["verdict_changes"] == 51 and d["low_cov_changes"] == 23
    assert d["high_cov_coarse_keep"] == 51 and d["high_cov_kept_keep"] == 25


def test_r13_annual_report_audit_coverage():
    d = FIX["r13_annual_coverage"]
    assert d["rows"] == 100 and d["annual_ok"] == 100
    assert d["annual_full"] == 94 and d["annual_summary"] == 6
    assert d["audit_standard_true"] == 100


def test_r14_dividend_table_pending_and_predisclosure():
    d = FIX["r14_dividend_tables"]
    assert d["fhps_2026h1_rows"] == 1061
    assert d["pre_disclosure_rows"] == 163 and d["pre_disclosure_with_cash"] == 0
    assert d["implemented_with_cash_rows"] == 875 and d["pending_with_cash_rows"] == 13
    # 中信证券 2026 中期 0.427 元只是"股东大会决议通过"（未实施）→ 不计入 TTM
    assert d["citic_600030_2026h1_status"] != "实施分配"
    assert d["citic_600030_2026h1_plan_dps"] == pytest.approx(0.427, abs=0.001)
    assert d["citic_600030_implemented_only_dps"] == pytest.approx(0.41)


# ── 契约 / 校验器 / 决策卡示例 / 预测账本 ─────────────────────────────────────

@requires_pilot_data
def test_validate_all_contracts():
    """examples 三张决策卡（含语义公式）、manifest、report frontmatter、pilot 预测账本全部通过。"""
    assert PRED_PATH.exists(), f"缺少 pilot 预测账本：{PRED_PATH}"
    assert validate.cmd_all() == 0


@pytest.mark.parametrize("fname,action", [
    ("card_002128_电投能源.json", "WAIT"),
    ("card_601838_成都银行.json", "WAIT"),
    ("card_601318_中国平安.json", "HOLD"),
])
def test_decision_card_examples_have_action_and_buy_price(fname, action):
    d = json.loads((STANDARDS / "examples" / fname).read_text(encoding="utf-8"))
    assert d["action"] == action
    assert d["price"] > d["buy_price"], "示例都是现价高于买入价 → 新钱等待"
    assert d["versions"]["policy_version"].endswith("-draft")
    assert d["evidence_grade"] == "A"


@requires_pilot_data
def test_all_example_cards_follow_buy_rules():
    """全部示例卡：过 schema + 语义校验；现价低于买线却非 BUY 的只能是证据 B（被证据门槛挡住）。"""
    cards = sorted((STANDARDS / "examples").glob("card_*.json"))
    assert len(cards) >= 11, "至少包含 Top10（10 只，其中 601318 为 #18 对照）+ 电投/成都/平安/… 11 张"
    for p in cards:
        d = json.loads(p.read_text(encoding="utf-8"))
        assert d["action"] in ("BUY", "WAIT", "HOLD", "REDUCE", "AVOID")
        assert d["versions"]["policy_version"].endswith("-draft")
        if d["action"] != "BUY" and d["price"] <= d["buy_price"]:
            assert d["evidence_grade"] != "A", f"{p.name}: 现价低于买线且证据 A 却不是 BUY，违反规则"
    # Top10 基准：覆盖 10 只 strict top10 代码
    md = (PILOT / "top10_baseline_2026-12-30.md").read_text(encoding="utf-8")
    for c in ["002128", "000807", "601600", "600938", "600926", "920599", "603444", "601838", "002532", "300750"]:
        assert c in md, f"top10_baseline 缺少 {c}"


@requires_pilot_data
def test_pilot_predictions_ledger_shape():
    ledger = json.loads(PRED_PATH.read_text(encoding="utf-8"))
    ids = [e["id"] for e in ledger["entries"]]
    assert len(ids) >= 45 and len(set(ids)) == len(ids)  # 原有 18 + Top10 新增 27
    assert all(e["status"] == "open" for e in ledger["entries"])
    # 每张卡引用的 predictions id 都在账本里
    ledger_ids = set(ids)
    for p in sorted((STANDARDS / "examples").glob("card_*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        assert set(d["predictions"]) <= ledger_ids, f"{p.name} 引用了账本中不存在的预测 id"


@pytest.mark.xfail(reason="R15 已知数据 bug：deep 文本的 EPS 与年报实际股本/净利不勾稽（云铝 2025 实际 1.75 vs deep 2.119；中铝 0.74 vs deep 1.255），曾导致旧严格版“Q4 隐含亏损/断崖”误判", strict=False)
def test_r15_deep_eps_must_reconcile_with_annual_report():
    # 实际（年报原文）：归母 / 总股本
    actual = {"000807": round(60.55 / 34.6796, 2), "601600": round(126.74 / 171.5563, 2)}
    deep = {"000807": 2.119, "601600": 1.255}
    for code in actual:
        assert actual[code] == pytest.approx(deep[code], abs=0.02), f"{code}: 年报实际 EPS {actual[code]} != deep {deep[code]}"


def test_decision_card_semantic_errors_detect_bad_math():
    """负例：把买入价故意改错，语义校验必须能抓到（防止校验器空转）。"""
    d = json.loads((STANDARDS / "examples" / "card_002128_电投能源.json").read_text(encoding="utf-8"))
    bad = dict(d)
    bad["buy_price"] = 99.0
    errs = validate.decision_card_semantic_errors(bad)
    assert any("buy_price" in e for e in errs)
    bad2 = json.loads(json.dumps(d))
    bad2["scenarios"]["base"]["probability"] = 0.9
    errs2 = validate.validate(bad2, json.loads((STANDARDS / "schemas" / "decision_card.schema.json").read_text(encoding="utf-8")))
    # schema 允许 0.9，但语义校验应报概率和 != 1
    assert not errs2
    assert any("概率之和" in e for e in validate.decision_card_semantic_errors(bad2))
