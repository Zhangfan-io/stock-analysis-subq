# -*- coding: utf-8 -*-
"""从 round_02 试点的只读快照 + a-share-value-screen/data/fhps_*.csv 生成回归测试 fixtures。

用法：python standards/scripts/build_fixtures.py
输出：standards/fixtures/round02_fixtures.json
（fixtures 是测试用事实快照；不要手工改数字，改逻辑后重跑本脚本并检查 diff。）
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd

STANDARDS = Path(__file__).resolve().parents[1]
WORKSPACE = STANDARDS.parents[1]
PILOT = WORKSPACE / "a-share-value-screen" / "output" / "round_02_pilot_2026-12-30"
SNAP = PILOT / "snapshot"
DATA = WORKSPACE / "a-share-value-screen" / "data"
OUT = STANDARDS / "fixtures" / "round02_fixtures.json"


def fnum(x, default=None):
    try:
        v = float(x)
        return default if pd.isna(v) else v
    except Exception:
        return default


def div_table():
    a = pd.read_csv(DATA / "fhps_2025a.csv", dtype=str, encoding="utf-8-sig")
    b = pd.read_csv(DATA / "fhps_2026h1.csv", dtype=str, encoding="utf-8-sig")
    for d in (a, b):
        d["代码"] = d["代码"].astype(str).str.zfill(6)
        d["cash"] = pd.to_numeric(d["现金分红-现金分红比例"], errors="coerce")
    return a, b


def main():
    a25, b26h1 = div_table()
    ev = {e["code"]: e for e in json.loads((SNAP / "evidence_all.json").read_text(encoding="utf-8"))}
    st = pd.read_csv(SNAP / "strict_top100.csv", dtype={"code": str}, encoding="utf-8-sig")
    t100 = pd.read_csv(SNAP / "top100.csv", dtype={"代码": str}, encoding="utf-8-sig")
    au = pd.read_csv(SNAP / "strict_audit_2026-12-30.csv", dtype={"code": str}, encoding="utf-8-sig").fillna("")
    ctx = json.loads((SNAP / "context_2026-12-30.json").read_text(encoding="utf-8"))
    st["code"] = st["code"].astype(str).str.zfill(6)
    t100["代码"] = t100["代码"].astype(str).str.zfill(6)

    fx = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "note": "回归测试用只读事实快照；来源=round_02_pilot snapshot + a-share-value-screen/data/fhps_2025a.csv & fhps_2026h1.csv。",
    }

    # ---------- R01 新产业 ----------
    a = a25[a25["代码"] == "300832"]
    b = b26h1[b26h1["代码"] == "300832"]
    dps_25 = float(a["cash"].sum()) / 10.0 if len(a) else 0.0
    dps_26h1 = float(b["cash"].fillna(0).sum()) / 10.0 if len(b) else 0.0
    price_300832 = 61.52
    fx["r01_new_industry_300832"] = {
        "fy2025_cash_per_share": round(dps_25, 4),
        "has_2026h1_row": bool(len(b)),
        "fy2025_ex_dates": a["除权除息日"].dropna().tolist(),
        "price": price_300832,
        "expected_ttm_dps": round(dps_25 + dps_26h1, 4),
        "expected_yield_pct": round((dps_25 + dps_26h1) / price_300832 * 100, 2),
        "old_report_div_pct": 3.9,
        "bug_note": "旧自选股报告写 3.90%（2025 末期 1.20 + 2026 中期 1.20）；fhps_2026h1 无 300832，实际只有一笔 1.20",
    }

    # ---------- R02 平安派息率 ----------
    ev_pa = ev["601318"]
    net_pa = float(au.loc[au["code"] == "601318", "ar_net_profit"].iloc[0]) / 1e8
    div_pa = 488.91
    fx["r02_pingan_601318"] = {
        "fy2025_net_profit_yi": round(net_pa, 2),
        "fy2025_dividend_total_yi": div_pa,
        "fy2025_dps": 2.70,
        "fy2025_interim_dps": 0.95,
        "fy2025_final_dps": 1.75,
        "opat_2025_yi": 1344.15,
        "expected_payout_pct": round(div_pa / net_pa * 100, 2),
        "old_payout_pct": float(ev_pa["derived"].get("payout_2025_pct")),
        "bug_note": "旧 evidence 的 payout_2025_pct 只用了年度末期 1.75，漏了中期 0.95",
    }

    # ---------- R03 / R04 电投能源 ----------
    a = a25[a25["代码"] == "002128"]
    ev_dt = ev["002128"]
    net_dt = float(au.loc[au["code"] == "002128", "ar_net_profit"].iloc[0]) / 1e8
    shares_dt = 22.41573493
    interim_dt, annual_dt = 0.30, float(a["cash"].iloc[0]) / 10.0
    reports = ev_dt["research"].get("reports", [])
    rk = next((r for r in reports if r.get("institution") == "开源证券" and r.get("date", "").startswith("2026-10")), None)
    gs = next((r for r in reports if r.get("institution") == "国盛证券" and r.get("date", "").startswith("2026-09")), None)
    fx["r03_diantou_002128"] = {
        "fy2025_interim_dps": interim_dt,
        "fy2025_annual_dps": annual_dt,
        "fy2025_total_dps": round(interim_dt + annual_dt, 4),
        "shares_2025_yi": shares_dt,
        "fy2025_net_profit_yi": round(net_dt, 4),
        "expected_payout_pct": round((interim_dt + annual_dt) * shares_dt / net_dt * 100, 2),
        "price": 26.50,
        "static_old_yield_pct": round(annual_dt / 26.50 * 100, 2),
        "correct_fy2025_yield_pct": round((interim_dt + annual_dt) / 26.50 * 100, 2),
        "old_payout_pct": float(ev_dt["derived"].get("payout_2025_pct")),
    }
    fx["r04_diantou_consensus"] = {
        "em_mean_2026": ev_dt["research"]["consensus_eps"].get("2026", {}).get("mean"),
        "em_n": ev_dt["research"]["consensus_eps"].get("2026", {}).get("n"),
        "em_min": ev_dt["research"]["consensus_eps"].get("2026", {}).get("min"),
        "em_max": ev_dt["research"]["consensus_eps"].get("2026", {}).get("max"),
        "reports": [
            {"institution": r.get("institution"), "date": r.get("date"), "eps2026": r.get("eps2026"), "eps2027": r.get("eps2027")}
            for r in reports[:3]
        ],
        "kaiyuan_eps2026": (rk or {}).get("eps2026"),
        "guosheng_eps2026": (gs or {}).get("eps2026"),
        "shares_now_yi": 31.26,
        "guosheng_implied_np_yi": round((gs or {}).get("eps2026", 0) * 31.26, 2),
        "np_9m_2026_yi": 76.85,
        "q3_single_np_2026_yi": 23.92,
        "expected_implied_pe26_kaiyuan": round(26.50 / (rk or {}).get("eps2026", 1), 2),
        "bug_note": "东财一致 3.02=(开源3.44+国盛2.60)/2；国盛2.60≈其4月3.64×22.42/31.26，按新股本折算旧预测、未更新9M；n=2 不作估值锚",
    }

    # ---------- R05 成都银行 ----------
    a = a25[a25["代码"] == "601838"]
    b = b26h1[b26h1["代码"] == "601838"]
    d25 = float(a["cash"].iloc[0]) / 10.0
    d26h1 = float(b["cash"].iloc[0]) / 10.0
    price_cd, eps_base, payout = 21.88, 3.20, 0.30
    fx["r05_chengdu_601838"] = {
        "fy2025_dps": d25,
        "fy2026h1_dps": d26h1,
        "ttm_sum_dps": round(d25 + d26h1, 4),
        "ttm_sum_yield_pct": round((d25 + d26h1) / price_cd * 100, 2),
        "fy2025_payout_pct_reported": 30.04,
        "fy2026h1_payout_pct_reported": 30.02,
        "price": price_cd,
        "eps_base_2026": eps_base,
        "payout_base": payout,
        "normalized_dps": round(eps_base * payout, 4),
        "normalized_yield_pct": round(eps_base * payout / price_cd * 100, 2),
        "bug_note": "6.44%=(0.921+0.489)/21.88 把两个年度/半年度派息相加；30%派息率正常化后约4.4%",
    }

    # ---------- R06/R07 alerts 输入 ----------
    fx["r06_r07_alerts"] = {
        "fx_hkd_cny": ctx["fx"]["HKDCNY"],
        "policy": ctx["policy"],
        "holdings": [
            {"code": h["code"], "name": h["name"], "currency": h["currency"], "shares": h["shares"], "price": h["price"],
             "market_value_cny": h["market_value_cny"], "weight_pct": h["weight_pct"]}
            for h in ctx["holdings"]
        ],
        "board_lots": {"02601.HK": 200, "02628.HK": 1000},
        "expected_lot_rounded_order_shares": {"02601.HK": 0, "02628.HK": 2000},
        "tool_plan_order_shares": {r["code"]: r["order_shares"] for r in ctx["rebalance_plan"]["rows"]},
        "tool_plan_target_sum_pct": ctx["rebalance_plan"]["capped_stock_target_pct"],
        "expected_target_sum_pct_if_cap_rule_consistent": 70.0,
    }

    # ---------- R08 吉林高速 ----------
    ev_jl = ev["601518"]
    row_jl = st[st["code"] == "601518"].iloc[0]
    fx["r08_jilin_601518"] = {
        "research_ok": bool(ev_jl["research"].get("ok")),
        "research_error": ev_jl["research"].get("error"),
        "derived_institution_count_6m": ev_jl["derived"].get("research_institution_count_6m"),
        "evidence_grade": row_jl["evidence_grade"],
        "verdict": row_jl["verdict"],
        "bug_note": "接口 KeyError 被当成 0 研报 → C 级/watch；正确做法：UNKNOWN，不据此触发门槛",
    }

    # ---------- R09 新闻误报 ----------
    fps = []
    for code in ["002001", "600030", "601877", "002602", "600461"]:
        e = ev[code]
        hits = (e.get("news") or {}).get("risk_hits") or []
        for h in hits[:1]:
            fps.append({"code": code, "name": e["name"], "keywords": h.get("keywords"), "title": h.get("title"), "date": h.get("date")})
    fx["r09_news_false_positives"] = fps

    # ---------- R10 外资口径 ----------
    e_al = ev["601600"]
    holders = (e_al.get("deep") or {}).get("top10") or (e_al.get("deep") or {}).get("holders") or []
    fx["r10_foreign_aluminum_601600"] = {
        "foreign_ratio_sum": e_al["derived"].get("foreign_ratio_sum"),
        "top10_names": [h.get("name") for h in holders][:6] if holders else None,
        "h_share_nominee_pct": 22.95,
        "northbound_a_pct": 4.30,
        "bug_note": "27.25=22.95(H股代理人)+4.30(陆股通)，不应合并称外资/北向",
    }

    # ---------- R11 覆盖/门槛 ----------
    m = st.merge(t100[["代码", "判定"]], left_on="code", right_on="代码", how="left", suffixes=("", "_coarse"))
    m["low"] = m["research_inst_6m"].astype(float) < 2
    m["changed"] = m["coarse_verdict"] != m["verdict"]
    fx["r11_coverage_summary"] = {
        "low_cov_n": int(m["low"].sum()),
        "low_cov_strict_keep": int(((m["low"]) & (m["verdict"] == "keep")).sum()),
        "low_cov_coarse_keep": int(((m["low"]) & (m["coarse_verdict"] == "keep")).sum()),
        "low_cov_coarse_keep_to_watch": int(((m["low"]) & (m["coarse_verdict"] == "keep") & (m["verdict"] == "watch")).sum()),
        "low_cov_coarse_keep_to_reject": int(((m["low"]) & (m["coarse_verdict"] == "keep") & (m["verdict"] == "reject")).sum()),
        "verdict_changes": int(m["changed"].sum()),
        "low_cov_changes": int((m["changed"] & m["low"]).sum()),
        "high_cov_coarse_keep": int(((~m["low"]) & (m["coarse_verdict"] == "keep")).sum()),
        "high_cov_kept_keep": int(((~m["low"]) & (m["coarse_verdict"] == "keep") & (m["verdict"] == "keep")).sum()),
        "bug_note": "严格版摘要写'硬门槛拦下 0 只'，实际低覆盖股无一只 keep，其中 19 只粗筛为 keep（18→watch，1→reject）",
    }

    # ---------- R12 单调性 ----------
    keep = m[m["verdict"] == "keep"]
    nonkeep = m[m["verdict"] != "keep"]
    top_nonkeep = nonkeep.sort_values("strict_final", ascending=False).iloc[0]
    min_keep = keep.sort_values("strict_final", ascending=True).iloc[0]
    fx["r12_monotonicity"] = {
        "max_nonkeep_final": float(top_nonkeep["strict_final"]),
        "max_nonkeep_name": top_nonkeep["name"],
        "max_nonkeep_verdict": top_nonkeep["verdict"],
        "min_keep_final": float(min_keep["strict_final"]),
        "min_keep_name": min_keep["name"],
        "bug_note": "watch 81.1（天山铝业）排在 keep 72.6（百隆东方）之前；且招商证券 agent 排46→final 30 靠旧量化分",
    }

    # ---------- R13 审计/年报覆盖 ----------
    fx["r13_annual_coverage"] = {
        "rows": int(len(au)),
        "annual_ok": int((au["annual_ok"].astype(str).str.lower() == "true").sum()),
        "annual_full": int((au["annual_doc_kind"] == "full").sum()),
        "annual_summary": int((au["annual_doc_kind"] == "summary").sum()),
        "audit_standard_true": int((au["annual_audit_standard"].astype(str).str.lower() == "true").sum()),
        "note": "round_01 14:32 严格版发布时未读年报；15:19 审计才补到 100/100（94 全文+6 摘要）",
    }

    # ---------- R14 中期分红表 ----------
    b = b26h1.copy()
    pending = b[(b["cash"] > 0) & (b["方案进度"] != "实施分配")]
    implemented = b[(b["cash"] > 0) & (b["方案进度"] == "实施分配")]
    a_030 = a25[a25["代码"] == "600030"]
    b_030 = b26h1[b26h1["代码"] == "600030"]
    fx["r14_dividend_tables"] = {
        "fhps_2026h1_rows": int(len(b26h1)),
        "pre_disclosure_rows": int((b26h1["方案进度"] == "预披露").sum()),
        "pre_disclosure_with_cash": int(((b26h1["方案进度"] == "预披露") & (b26h1["cash"] > 0)).sum()),
        "implemented_with_cash_rows": int(len(implemented)),
        "pending_with_cash_rows": int(len(pending)),
        "pending_names": pending["名称"].head(15).tolist(),
        "citic_600030_fy2025_dps": float(a_030["cash"].iloc[0]) / 10.0 if len(a_030) else None,
        "citic_600030_2026h1_plan_dps": float(b_030["cash"].iloc[0]) / 10.0 if len(b_030) else None,
        "citic_600030_2026h1_status": b_030["方案进度"].iloc[0] if len(b_030) else None,
        "citic_600030_implemented_only_dps": float(a_030["cash"].iloc[0]) / 10.0 if len(a_030) else None,
        "bug_note": "'2026中期分红1061条' 含163条预披露(无现金)；13条已通过未实施(如中信证券0.427元)被计入TTM",
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(fx, ensure_ascii=False, indent=1), encoding="utf-8")
    print("written", OUT, "bytes", OUT.stat().st_size)
    print(json.dumps({k: v for k, v in fx.items() if k.startswith("r")}, ensure_ascii=False, indent=1)[:3000])


if __name__ == "__main__":
    main()
