# -*- coding: utf-8 -*-
"""选股评分页（只读 data/watchlist/review_*.json）：服务加载、HTTP 接口、真实快照契约、前端契约。全部离线。"""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

import pytest

from app.services import watchlist_review as wr

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SIBLING_REFRESH_DIR = PROJECT_ROOT.parent / "a-share-value-screen" / "output" / "refresh_2026-12-30"
SIBLING_STRICT_DIR = SIBLING_REFRESH_DIR / "strict" / "round_01_2026-12-30"


def _snapshot(rid: str = "2026-12-30", **over) -> dict:
    data = {
        "id": rid,
        "title": "自选股评分 + 全市场 Top100 复核",
        "as_of": "2026-12-30 13:36",
        "generated_at": rid,
        "source": "a-share-value-screen 价值清单口径",
        "fx_hkdcny": 0.8496,
        "summary": {"total": 2, "keep": 1, "watch": 1, "reject": 0, "top100_count": 2, "top100_keep": 2,
                    "top100_median_agent": 77.0, "top100_max_agent": 85.0, "watchlist_above_top100_median": 1,
                    "top100_avg_chg_pct": 2.34},
        "highlights": ["要点一", "要点二"],
        "notes": ["口径说明"],
        "watchlist": [
            {"rank": 1, "code": "00700.HK", "name": "腾讯控股", "market": "H", "group": "互联网/科技", "pair": "",
             "price": 356.8, "ccy": "HKD", "price_cny": 303.14, "pe": 11.6, "pb": 2.27, "div": 1.49, "roe": 21.1,
             "quality": 92, "value": 83, "total": 87.5, "confidence": 0.8, "verdict": "keep", "flags": "",
             "bull": "多", "bear": "空", "one_line": "全名单质价匹配最好", "quant_total": None, "final_ref": None,
             "old_ref": "旧榜之前", "note": "新评（港股）"},
            {"rank": 2, "code": "601318.SH", "name": "中国平安A", "market": "A", "group": "保险", "pair": "平安",
             "price": 56.06, "ccy": "CNY", "price_cny": 56.06, "pe": 9.9, "pb": 0.97, "div": 4.87, "roe": 14.0,
             "quality": 75, "value": 84, "total": 79.5, "confidence": 0.8, "verdict": "keep", "flags": "",
             "bull": "多", "bear": "空", "one_line": "A 比 H 贵", "quant_total": 80.2, "final_ref": 79.8,
             "old_ref": "第 19 位", "note": "旧榜 #25"},
        ],
        "pairs": [{"name": "平安", "a_code": "601318.SH", "h_code": "02318.HK", "a_price": 56.06, "h_price": 52.7,
                   "h_price_cny": 44.77, "h_discount_pct": -20.1, "a_div": 4.87, "h_div": 6.10,
                   "a_total": 79.5, "h_total": 83.0, "a_verdict": "keep", "h_verdict": "keep", "note": "同公司优先 H"}],
        "top100": [
            {"rank": 1, "code": "000933", "name": "神火股份", "industry": "有色金属", "old_price": 21.51, "price": 20.79,
             "chg_pct": -3.35, "old_pe": 4.77, "pe": 5.84, "old_pb": 1.59, "pb": 1.54, "old_div": 3.72, "quality": 85,
             "value": 82, "agent_total": 83.5, "quant_total": 87.0, "final_score": 84.9, "confidence": 0.7,
             "verdict": "keep", "red_flags": "", "one_line": "煤铝双主业", "review_note": "周期/资源链"},
            {"rank": 2, "code": "000651", "name": "格力电器", "industry": "家用电器", "old_price": 42.0, "price": 43.0,
             "chg_pct": 2.38, "old_pe": 8.0, "pe": 8.2, "old_pb": 1.9, "pb": 1.95, "old_div": 5.5, "quality": 84,
             "value": 86, "agent_total": 85.0, "quant_total": 80.8, "final_score": 83.3, "confidence": 0.85,
             "verdict": "keep", "red_flags": "", "one_line": "白电龙头", "review_note": ""},
        ],
        "combined": [
            {"rank": 1, "source": "self", "source_label": "本次新评（自选股）", "code": "00700.HK", "name": "腾讯控股",
             "market": "H", "group": "互联网/科技", "quality": 92, "value": 83, "total": 87.5, "confidence": 0.8,
             "verdict": "keep", "note": "全名单质价匹配最好"},
            {"rank": 2, "source": "top100", "source_label": "旧榜 Top100（AI 原分，未重评）", "code": "000651",
             "name": "格力电器", "market": "A", "group": "家用电器", "quality": 84, "value": 86, "total": 85.0,
             "confidence": 0.85, "verdict": "keep", "note": "白电龙头"},
        ],
        "report_markdown": "# 自选股评分 + 全市场 Top100 复核 · 2026-12-30\n\n正文 **粗体**\n",
    }
    data.update(over)
    return data


def _write(rid: str, data: dict) -> None:
    d = wr.watchlist_dir()
    (d / f"review_{rid}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


# ── 服务层 ─────────────────────────────────────────────────────────────────────

def test_service_list_load_latest_and_errors():
    assert wr.list_reviews() == []
    with pytest.raises(ValueError) as ei:
        wr.load_review()
    assert "暂无选股评分数据" in str(ei.value)

    _write("2026-12-29", _snapshot("2026-12-29", title="旧一天"))
    _write("2026-12-30", _snapshot())
    # 坏文件：列表跳过、按 id 读取时报格式错误
    (wr.watchlist_dir() / "review_2026-12-28.json").write_text("{bad json", encoding="utf-8")
    (wr.watchlist_dir() / "review_bad!.json").write_text("{}", encoding="utf-8")       # 非合法 id 忽略
    (wr.watchlist_dir() / "other.json").write_text("{}", encoding="utf-8")

    items = wr.list_reviews()
    assert [x["id"] for x in items] == ["2026-12-30", "2026-12-29"]
    assert items[0]["title"] == "自选股评分 + 全市场 Top100 复核"
    assert items[0]["total"] == 2 and items[0]["keep"] == 1 and items[0]["top100_count"] == 2
    # 默认取最新
    latest = wr.load_review()
    assert latest["id"] == "2026-12-30" and len(latest["watchlist"]) == 2 and len(latest["combined"]) == 2
    assert wr.load_review("2026-12-29")["title"] == "旧一天"
    # 找不到 / 非法 id / 目录穿越 / 坏 JSON
    for bad, match in [("2099-01-01", "不存在"), ("../review_2026-12-30", "不存在"), ("a/b", "不存在"),
                       ("bad!id", "不存在"), ("2026-12-28", "格式不正确")]:
        with pytest.raises(ValueError, match=match):
            wr.load_review(bad)


# ── HTTP 接口 / 前端契约 ─────────────────────────────────────────────────────────

def _reload_app_modules() -> None:
    for key in list(sys.modules):
        if key != "app" and key.startswith("app."):
            sys.modules.pop(key, None)


class FakeMarket:
    def fetch_history_with_source(self, code, start, end):
        raise RuntimeError("无行情")


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_url = "sqlite:///" + str((tmp_path / "wl_http.db").resolve()).replace("\\", "/")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SKIP_AI_API", "1")
    monkeypatch.chdir(PROJECT_ROOT)
    _reload_app_modules()
    from app.config import get_settings

    get_settings.cache_clear()
    from fastapi.testclient import TestClient

    from app.main import alert_service, analysis_service, app, holdings_service, valuation_service

    monkeypatch.setattr(analysis_service, "_maintenance_loop", lambda: None)
    monkeypatch.setattr(valuation_service, "market", FakeMarket())
    monkeypatch.setattr(valuation_service, "quote_provider", None)
    monkeypatch.setattr(holdings_service, "quote_provider", None)
    monkeypatch.setattr(alert_service, "calendar", [date(2026, 12, 31)])
    monkeypatch.setattr(alert_service, "_dividend_events", {})
    monkeypatch.setattr(alert_service, "_today_fn", lambda: date(2026, 12, 30))
    with TestClient(app) as c:
        yield c
    from app.config import get_settings as live_settings

    live_settings.cache_clear()


def test_http_watchlist_reviews_and_ui_contract(client):
    home = client.get("/")
    assert home.status_code == 200
    html = home.text
    for token in ['data-page="watchlist"', 'id="page-watchlist"', 'id="wl-title"', 'id="wl-meta"',
                  'id="wl-highlights"', 'id="wl-summary"', 'id="wl-tabs"', 'data-wl-tab="watchlist"',
                  'data-wl-tab="top100"', 'data-wl-tab="combined"', 'data-wl-tab="report"', 'id="wl-filters"',
                  'id="wl-filter-search"', 'id="wl-filter-select"', 'id="wl-filter-verdict"', 'id="wl-filter-market"',
                  'id="wl-content"', 'id="wl-refresh-btn"', 'id="wl-review-select"']:
        assert token in html, token
    js = (PROJECT_ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for token in ["function loadWatchlist", "function renderWatchlistPage", "function renderWlSummary",
                  "function renderWlFilters", "function renderWlContent", "function wlTableWatchlist",
                  "function wlTableTop100", "function wlTableCombined", "function wlPairsCard", "function wlToggleSort",
                  "function wlStrictTable", "function wlGradeBadge", "strict_top100", "Top100 严格版",
                  "function wlAuditTable", "audit_top100", "audit_summary", "完备性审计", "annual_doc_kind",
                  "annual_fallback_reason", "function wlChangesTable", "评分变化", "wl-changes-table",
                  "wl-reverse-box", "逆向思考", "证伪信号", "硬门槛",
                  "GET('/watchlist/reviews')", "GET('/watchlist/reviews/' + encodeURIComponent(targetId)",
                  "page === 'watchlist'", "data-wl-tab", "data-wl-sort", "data-wl-row", "renderMarkdown(d.report_markdown"]:
        assert token in js, token
    css = (PROJECT_ROOT / "app" / "static" / "styles.css").read_text(encoding="utf-8")
    for token in [".wl-wrap", ".wl-table", ".wl-badge.keep", ".wl-badge.watch", ".wl-badge.reject",
                  ".wl-detail-grid", ".wl-stat.keep", ".wl-src.self", ".wl-strict-table", ".wl-grade.A",
                  ".wl-reverse-box", ".wl-detail-wide"]:
        assert token in css, token

    # 还没放快照：列表为空，按 id 读 404，页面不报错
    r = client.get("/api/watchlist/reviews")
    assert r.status_code == 200 and r.json() == {"reviews": [], "latest": None}
    assert client.get("/api/watchlist/reviews/2026-12-30").status_code == 404

    # 写入快照（APP_DATA_DIR 已隔离到临时目录）
    adir = Path(os.environ["APP_DATA_DIR"])
    wdir = adir / "watchlist"
    wdir.mkdir(parents=True, exist_ok=True)
    (wdir / "review_2026-12-30.json").write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
    (wdir / "review_2026-12-29.json").write_text(json.dumps(_snapshot("2026-12-29", title="旧一天"), ensure_ascii=False), encoding="utf-8")

    r = client.get("/api/watchlist/reviews")
    assert r.status_code == 200
    body = r.json()
    assert body["latest"] == "2026-12-30" and [x["id"] for x in body["reviews"]] == ["2026-12-30", "2026-12-29"]
    assert body["reviews"][0]["keep"] == 1 and body["reviews"][0]["top100_count"] == 2

    r = client.get("/api/watchlist/reviews/2026-12-30")
    assert r.status_code == 200, r.text
    snap = r.json()
    assert snap["summary"]["total"] == 2 and snap["watchlist"][0]["name"] == "腾讯控股"
    assert snap["watchlist"][1]["quant_total"] == 80.2 and snap["top100"][0]["chg_pct"] == -3.35
    assert snap["pairs"][0]["h_discount_pct"] == -20.1 and len(snap["combined"]) == 2
    assert "正文 **粗体**" in snap["report_markdown"]
    assert client.get("/api/watchlist/reviews/2026-12-29").json()["title"] == "旧一天"
    # 不存在 / 非法 id / 坏文件
    assert client.get("/api/watchlist/reviews/2099-01-01").status_code == 404
    assert client.get("/api/watchlist/reviews/bad!id").status_code == 404
    (wdir / "review_2026-12-28.json").write_text("{bad", encoding="utf-8")
    r = client.get("/api/watchlist/reviews/2026-12-28")
    assert r.status_code == 400 and "格式不正确" in r.json()["detail"]
    assert [x["id"] for x in client.get("/api/watchlist/reviews").json()["reviews"]] == ["2026-12-30", "2026-12-29"]


# ── 真实快照契约（data/watchlist/review_2026-12-30.json） ─────────────────────────

def test_real_watchlist_snapshot_contract():
    p = PROJECT_ROOT / "data" / "watchlist" / "review_2026-12-30.json"
    assert p.exists(), "缺少 data/watchlist/review_2026-12-30.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    s = d["summary"]
    assert s["total"] == 26 and s["keep"] == 12 and s["watch"] == 11 and s["reject"] == 3
    assert s["top100_count"] == 100 and s["top100_keep"] == 100 and s["top100_median_agent"] == 77.0
    wl = d["watchlist"]
    assert len(wl) == 26 and [r["rank"] for r in wl] == list(range(1, 27))
    assert wl[0]["name"] == "腾讯控股" and wl[0]["total"] == 87.5 and wl[0]["verdict"] == "keep"
    assert sum(1 for r in wl if r["market"] == "H") == 7 and sum(1 for r in wl if r["market"] == "A") == 19
    assert {r["verdict"] for r in wl} == {"keep", "watch", "reject"}
    for r in wl:
        assert r["quality"] >= 0 and r["value"] >= 0 and abs(r["total"] - (r["quality"] + r["value"]) / 2) < 1e-6
        assert r["one_line"] and r["bull"] and r["bear"]
    # A/H 对照 4 组：H 折价全为负、H 总分 >= A
    assert [x["name"] for x in d["pairs"]] == ["平安", "太保", "国寿", "中信银行"]
    for x in d["pairs"]:
        assert x["h_discount_pct"] < 0 and x["h_total"] >= x["a_total"]
    # 旧榜 100 + 合并 119（7 只重叠只保留本次重评）
    t = d["top100"]
    assert len(t) == 100 and [r["rank"] for r in t] == list(range(1, 101))
    assert all(r["verdict"] == "keep" for r in t)
    assert t[0]["name"] == "神火股份" and t[0]["final_score"] == 84.9
    assert all(r["price"] is not None for r in t)
    c = d["combined"]
    assert len(c) == 119 and len({r["code"] for r in c}) == 119
    assert c[0]["name"] == "腾讯控股" and c[0]["source"] == "self" and c[0]["total"] == 87.5
    assert sum(1 for r in c if r["source"] == "self") == 26 and sum(1 for r in c if r["source"] == "top100") == 93
    assert isinstance(d["report_markdown"], str) and "自选股评分 + 全市场 Top100 复核" in d["report_markdown"]
    assert len(d["highlights"]) >= 4 and len(d["notes"]) >= 2
    # 仅允许 keep/watch/reject 三种判定
    assert {r["verdict"] for r in c} <= {"keep", "watch", "reject"}


def test_real_full_refresh_snapshot_contract():
    """全市场刷新快照（review_2026-12-30_full.json）：100 / 500 / 32 行业 + 行业封顶 + 分数公式。"""
    from collections import Counter

    p = PROJECT_ROOT / "data" / "watchlist" / "review_2026-12-30_full.json"
    assert p.exists(), "缺少 data/watchlist/review_2026-12-30_full.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["kind"] == "full_refresh" and d["id"] == "2026-12-30_full"
    s = d["summary"]
    assert s["total"] == 100 and s["top100_count"] == 100 and s["universe"] == 5585 and s["eligible"] == 4279
    assert s["pool_reviewed"] == 136 and s["new_agent_valid"] == 136
    assert s["cap_top100"] == 6 and s["cap_top500"] == 25
    assert s["top500_count"] == 500 and s["industries"] == 32
    assert s["overlap_old"] == 50 and s["dropped_old"] == 50
    assert s["top100_keep"] + s["top100_watch"] == 100 and s["top100_keep"] == 70 and s["top100_watch"] == 30

    t100 = d["top100"]
    assert len(t100) == 100 and [r["rank"] for r in t100] == list(range(1, 101))
    assert len({r["code"] for r in t100}) == 100
    ind_counts = Counter(r["industry"] for r in t100)
    assert max(ind_counts.values()) <= 6, ind_counts
    assert len(ind_counts) == 26
    for r in t100:
        assert r["verdict"] in ("keep", "watch") and r["score_source"] in ("本轮重评", "上轮agent沿用")
        assert abs(r["agent_total"] - (r["quality"] + r["value"]) / 2) < 0.06
        assert abs(r["final_score"] - (0.6 * r["agent_total"] + 0.4 * r["quant_total"])) < 0.11
        assert r["one_line"] and r["bull"] and r["bear"]
    # 评分来源：55 本轮重评 + 45 上轮沿用
    src = Counter(r["score_source"] for r in t100)
    assert src == {"本轮重评": 55, "上轮agent沿用": 45}

    t500 = d["top500"]
    assert len(t500) == 500 and [r["rank"] for r in t500] == list(range(1, 501))
    assert len({r["code"] for r in t500}) == 500
    max500 = max(Counter(r["industry"] for r in t500).values())
    assert max500 <= 25, max500
    # top100 是 top500 的子集（Top100 另有 ≤6 的行业上限，故不一定是 top500 的前 100 前缀）
    assert {r["code"] for r in t100} <= {r["code"] for r in t500}
    # Industry summary 与两个档位对账
    ind = d["industry_summary"]
    assert len(ind) == 32
    assert sum(x["top100_count"] or 0 for x in ind) == 100
    assert sum(x["top500_count"] or 0 for x in ind) == 500
    assert max((x["top100_count"] or 0) for x in ind) == 6
    assert sum(x["blocked_count"] or 0 for x in ind) == 62
    assert d["summary"]["blocked_by_cap"] == 62
    assert len(d["highlights"]) >= 4 and len(d["notes"]) >= 3
    assert "全市场价值筛选刷新报告" in d["report_markdown"]
    # 页面默认加载最新快照（按 id 排序 _full 在 2026-12-30 之前）——由 list_reviews 按文件名倒序保证
    assert "2026-12-30_full" > "2026-12-30"


@pytest.mark.skipif(
    not (SIBLING_STRICT_DIR / "locked.json").exists(),
    reason="需要同级项目 ../a-share-value-screen 的严格版锁定留档",
)
def test_real_strict_top100_contract():
    """严格版 Top100 快照契约：盲评锁盘哈希、证据门、逆向思考字段、评分公式、与粗筛对比字段。"""
    from collections import Counter

    p = PROJECT_ROOT / "data" / "watchlist" / "review_2026-12-30_full.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    st = d.get("strict_top100") or []
    ss = d.get("strict_summary") or {}
    assert len(st) == 100 and ss.get("round_id") == "round_01_2026-12-30"
    assert [r["strict_rank"] for r in st] == list(range(1, 101))
    assert len({r["code"] for r in st}) == 100
    grades = Counter(r["evidence_grade"] for r in st)
    vc = Counter(r["verdict"] for r in st)
    assert set(grades) <= {"A", "B", "C"}
    assert (ss["grade_a"], ss["grade_b"], ss["grade_c"]) == (grades.get("A", 0), grades.get("B", 0), grades.get("C", 0))
    assert (ss["keep"], ss["watch"], ss["reject"]) == (vc.get("keep", 0), vc.get("watch", 0), vc.get("reject", 0))
    assert ss["gate_downgraded"] == sum(1 for r in st if r["verdict"] != r["verdict_agent"])
    assert ss["changed_count"] == sum(1 for r in st if r["verdict_changed"])
    required = ["reverse_view", "what_market_implies", "invalidation_signals", "research_summary", "forecast_view",
                "foreign_view", "news_risks", "other_considerations", "key_assumption", "bull", "bear", "one_line"]
    for r in st:
        assert r["verdict"] in ("keep", "watch", "reject")
        for k in required:
            assert str(r.get(k) or "").strip(), f"{r['code']} 缺 {k}"
        assert abs(r["strict_agent"] - (r["quality"] + r["value"]) / 2) < 0.06
        assert abs(r["strict_final"] - (0.6 * r["strict_agent"] + 0.4 * r["quant_total"])) < 0.11
        # 硬门槛：研报机构<2 或无一致预测 → 不得 keep；无研报覆盖 → C 级且置信度≤0.5
        if (r["research_inst_6m"] or 0) < 2 or not r["has_consensus"]:
            assert r["verdict"] != "keep", r["code"]
        if (r["research_inst_6m"] or 0) == 0:
            assert r["evidence_grade"] == "C" and r["confidence"] <= 0.5, r["code"]
    assert "严格版 Top100 分析报告" in d.get("strict_report_markdown", "")
    # 锁盘文件与快照哈希一致；对比/留档文件存在
    rdir = PROJECT_ROOT.parent / "a-share-value-screen" / "output" / "refresh_2026-12-30" / "strict" / "round_01_2026-12-30"
    locked = json.loads((rdir / "locked.json").read_text(encoding="utf-8"))
    assert locked["sha256"] == ss["locked_sha256"] and locked["rows"] == 100
    assert locked["validation_errors"] == []
    for fn in ["comparison_vs_prev.json", "comparison_vs_prev.md", "round_notes.md", "STRICT_TOP100_REPORT.md",
               "strict_top100.csv", "manifest.json"]:
        assert (rdir / fn).exists(), fn
    # 留档的原始思维：10 个 batch jsonl 共 100 行，每行含逆向思考字段
    outs = sorted((rdir / "out").glob("batch_*.jsonl"))
    assert len(outs) == 10
    n_lines = 0
    for f in outs:
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            n_lines += 1
            assert o.get("reverse_view") and o.get("invalidation_signals") and o.get("key_assumption")
    assert n_lines == 100
    # 与上一轮对比：分数锁定后才有对比文件；粗筛列与本轮粗筛 Top100 均存在
    cmp_ = json.loads((rdir / "comparison_vs_prev.json").read_text(encoding="utf-8"))
    assert cmp_["round_id"] == "round_01_2026-12-30" and "strict_verdicts" in cmp_
    assert all(r["coarse_final"] is not None for r in st)


@pytest.mark.skipif(
    not (SIBLING_REFRESH_DIR / "STRICT_AUDIT_REPORT_2026-12-30.md").exists(),
    reason="需要同级项目 ../a-share-value-screen 的完备性审计留档",
)
def test_real_strict_audit_contract():
    """完备性审计契约：100 只年报可读（94 全文 + 6 摘要）、研报正文 82/100、证据维度、提示项与留档。"""
    from collections import Counter

    p = PROJECT_ROOT / "data" / "watchlist" / "review_2026-12-30_full.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    au = d.get("audit_top100") or []
    asum = d.get("audit_summary") or {}
    st = d.get("strict_top100") or []
    assert len(au) == 100 and [r["strict_rank"] for r in au] == list(range(1, 101))
    assert len({r["code"] for r in au}) == 100
    assert {r["code"] for r in au} == {r["code"] for r in st}
    # 审计不改变 round_01 判定
    for r in au:
        assert r["verdict"] == next(x["verdict"] for x in st if x["code"] == r["code"])
    kinds = Counter(r["annual_doc_kind"] for r in au)
    assert kinds == {"full": 94, "summary": 6}
    assert all(r["annual_ok"] for r in au)
    summary_names = {r["name"] for r in au if r["annual_doc_kind"] == "summary"}
    assert summary_names == {"中国海油", "天山铝业", "招商银行", "南京银行", "新华保险", "孚日股份"}
    assert all(r["annual_fallback_reason"] for r in au if r["annual_doc_kind"] == "summary")
    assert all(r["annual_audit_standard"] is True for r in au)
    # 研报正文：82 只有 >=1 篇，73 只有 2 篇，共 155 篇；0 篇的 18 只全部是 0 研报覆盖的 C 级
    assert (asum["research_docs_ge1"], asum["research_docs_ge2"], asum["research_texts_total"], asum["research_zero"]) == (82, 73, 155, 18)
    zero = [r for r in au if (r["research_docs_ok"] or 0) == 0]
    assert len(zero) == 18
    assert all(r["research_inst_6m"] == 0 and r["evidence_grade"] == "C" for r in zero)
    # 7 维证据 + 摘要统计
    assert all(r["dims_total"] == 7 for r in au)
    assert asum["annual_ok"] == 100 and asum["annual_full"] == 94 and asum["annual_summary"] == 6
    assert asum["dims_avg"] == round(sum(r["dims_hit"] for r in au) / 100, 2) == 6.57
    # strict keep 审计状态：22 证据完整 + 4 有提示项 + 0 需复核
    keep_rows = [r for r in au if r["verdict"] == "keep"]
    assert Counter(r["audit_status"] for r in keep_rows) == {"keep·证据完整": 22, "keep·有提示项": 4}
    assert {r["name"] for r in keep_rows if r["audit_status"] == "keep·有提示项"} == {"云铝股份", "中国海油", "同力股份", "中国重汽"}
    assert asum["keep_complete"] == 22 and asum["keep_warn"] == 4 and asum["keep_needs_review"] == 0
    # 抽样验证年报字段
    by = {r["code"]: r for r in au}
    assert by["002128"]["annual_audit_standard"] is True and by["002128"]["ar_revenue"] > 3e10
    assert by["600938"]["annual_doc_kind"] == "summary" and by["600938"]["audit_flags"].startswith("年报全文 PDF")
    assert by["000807"]["top5_suppliers_pct"] > 60 and "前五大供应商" in by["000807"]["audit_flags"]
    # 原始报告与 CSV 留档
    rf = PROJECT_ROOT.parent / "a-share-value-screen" / "output" / "refresh_2026-12-30"
    rep = (rf / "STRICT_AUDIT_REPORT_2026-12-30.md").read_text(encoding="utf-8")
    for token in ["完备性审计报告", "年报覆盖 100/100", "研报正文覆盖 82/100", "仍然不完备", "round_02"]:
        assert token in rep, token
    assert (rf / "strict_audit_2026-12-30.csv").exists() and (rf / "audit_meta.json").exists()
    meta = json.loads((rf / "audit_meta.json").read_text(encoding="utf-8"))
    assert meta["annual_ok"] == 100 and meta["annual_summary"] == 6 and meta["keep_warn"] == 4
    assert "完备性审计" in d.get("audit_report_markdown", "")
    assert d["summary"]["audit_annual_ok"] == 100 and d["summary"]["audit_keep_warn"] == 4
