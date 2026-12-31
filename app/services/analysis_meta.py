# -*- coding: utf-8 -*-
"""只读分析与规则元数据：研究标准、决策卡样例、持仓上下文快照、统一规则目录。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.services.holdings_analysis import analysis_dir

STANDARDS_DIR = Path(__file__).resolve().parents[2] / "standards"
CARD_FILE_RE = re.compile(r"^card_([A-Za-z0-9]+)_.*\.json$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def standards_payload() -> dict:
    versions = _read_json(STANDARDS_DIR / "VERSIONS.json") if (STANDARDS_DIR / "VERSIONS.json").exists() else {}
    docs = []
    specs = [
        ("policy", "POLICY · 投资政策（研究标准）", "POLICY.md"),
        ("method", "METHOD · 研究方法", "METHOD.md"),
        ("protocol", "PROTOCOL · Agent 协作协议", "PROTOCOL.md"),
        ("readme", "standards/README · 版本管理", "README.md"),
    ]
    files = (versions.get("rounds") or {}) if isinstance(versions, dict) else {}
    del files
    for key, title, fname in specs:
        p = STANDARDS_DIR / fname
        if not p.exists():
            continue
        md = p.read_text(encoding="utf-8")
        meta = versions.get(key) or {}
        docs.append({
            "key": "std_" + key,
            "std_key": key,
            "title": title,
            "version": str(meta.get("version") or ("0.2.0" if key == "readme" else "")),
            "status": str(meta.get("status") or ("active" if key != "policy" else "")),
            "updated_at": str(versions.get("updated_at") or ""),
            "markdown": md,
        })
    return {"versions": versions, "docs": docs}


def decision_cards() -> list[dict]:
    out: list[dict] = []
    if not STANDARDS_DIR.exists():
        return out
    for p in sorted((STANDARDS_DIR / "examples").glob("card_*.json")):
        m = CARD_FILE_RE.match(p.name)
        if not m:
            continue
        try:
            d = _read_json(p)
        except Exception:
            continue
        if isinstance(d, dict):
            d["_code"] = str(d.get("code") or m.group(1))
            out.append(d)
    return out


def decision_card(code: str) -> dict | None:
    key = str(code or "").strip().upper().split(".")[0]
    for d in decision_cards():
        if str(d.get("code") or "").upper() == key:
            return d
    return None


def list_contexts() -> list[dict]:
    d = analysis_dir()
    out: list[dict] = []
    if not d.exists():
        return out
    names: dict[str, dict] = {}
    for p in sorted(d.glob("context_*.md")):
        date_s = p.stem[len("context_"):]
        if not DATE_RE.match(date_s):
            continue
        names[date_s] = {"date": date_s, "name": f"context_{date_s}", "md": p, "json": None}
    for p in sorted(d.glob("context_*.json")):
        date_s = p.stem[len("context_"):]
        if not DATE_RE.match(date_s):
            continue
        rec = names.setdefault(date_s, {"date": date_s, "name": f"context_{date_s}", "md": None, "json": None})
        rec["json"] = p
    for date_s, rec in names.items():
        files = []
        size = 0
        mtime = 0.0
        for kind in ("md", "json"):
            f = rec.get(kind)
            if f and f.exists():
                files.append({"kind": kind, "filename": f.name, "size_kb": round(f.stat().st_size / 1024, 1)})
                size += f.stat().st_size
                mtime = max(mtime, f.stat().st_mtime)
        out.append({
            "date": date_s,
            "name": rec["name"],
            "scope": "holdings",
            "files": files,
            "size_kb": round(size / 1024, 1),
            "has_md": rec["md"] is not None and rec["md"].exists(),
            "has_json": rec["json"] is not None and rec["json"].exists(),
            "updated_at": _fmt_ts(mtime),
            "used_by": [p.name for p in sorted(d.glob("report_*.md")) if date_s in p.stem or _report_uses_context(p, date_s)],
        })
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


def _report_uses_context(report_path: Path, date_s: str) -> bool:
    try:
        head = report_path.read_text(encoding="utf-8-sig")[:1800]
    except Exception:
        return False
    return bool(re.search(rf"context_{re.escape(date_s)}", head)) or f'"date": "{date_s}"' in head


def _fmt_ts(ts: float) -> str:
    if not ts:
        return ""
    from datetime import datetime

    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def read_context(date_s: str) -> dict:
    date_s = str(date_s or "").strip()
    if not DATE_RE.match(date_s):
        raise ValueError("上下文不存在")
    d = analysis_dir()
    md_p = d / f"context_{date_s}.md"
    js_p = d / f"context_{date_s}.json"
    if not md_p.exists() and not js_p.exists():
        raise ValueError(f"上下文不存在：{date_s}")
    out = {"date": date_s, "name": f"context_{date_s}", "markdown": "", "json": None, "files": []}
    if md_p.exists():
        out["markdown"] = md_p.read_text(encoding="utf-8")
        out["files"].append(md_p.name)
    if js_p.exists():
        try:
            out["json"] = _read_json(js_p)
        except Exception:
            out["json"] = None
        out["files"].append(js_p.name)
    return out


# 非「个股批量」规则（说明性/流程性规则，工具只读展示；实际执行由外部 agent 完成）
READONLY_RULES = [
    {
        "id": "sel_industry_first", "scope": "selection", "name": "行业选优 · 先判定", "version": "v1.0",
        "purpose": "live", "kind": "preset", "is_standard": False, "readonly": True, "status": "active",
        "summary": "按申万行业分对话：先做行业选优，再用 2–3 只/对话做个股判定；差的行业可跳过。",
    },
    {
        "id": "sel_initial_r01", "scope": "selection", "name": "初筛（round_01 历史）", "version": "v1",
        "purpose": "live", "kind": "preset", "is_standard": False, "readonly": True, "status": "archived",
        "summary": "round_01 的粗筛阶段（历史流程，仅保留查看，不再作为新任务默认步骤）。",
    },
    {
        "id": "sel_strict_r01", "scope": "selection", "name": "严格版盲评（round_01 历史）", "version": "v1",
        "purpose": "live", "kind": "preset", "is_standard": False, "readonly": True, "status": "archived",
        "summary": "round_01 的严格版盲评阶段（盲评 → 锁盘 → 对比）；历史流程。",
    },
    {
        "id": "sel_audit_r01", "scope": "selection", "name": "完备性审计（不改分）", "version": "v1",
        "purpose": "live", "kind": "preset", "is_standard": False, "readonly": True, "status": "archived",
        "summary": "锁盘后补读年报与研报正文；只作审计附件，不修改评分。",
    },
    {
        "id": "holding_review", "scope": "holdings", "name": "持仓复核（holdings-review）", "version": "标准 v1.0",
        "purpose": "live", "kind": "standard", "is_standard": True, "readonly": True, "status": "active",
        "summary": "读上下文 → 逐只对照逻辑档案给 intact/watch/broken/unknown → report submit 提交；标准规则不变。",
    },
]
RULE_SCOPE_LABELS = {"stock": "个股分析", "selection": "选股 / 报告", "holdings": "持仓分析"}
# 规则用途：backtest=回测用（批量分析 / 成绩单，只读输入数据 + 固定输出合同）；
# live=当下用（外部 agent 研究流程，可联网/工具/多步，不进成绩单）；both=通用。
RULE_PURPOSE_LABELS = {"backtest": "回测用", "live": "当下用", "both": "通用"}


def unified_rules(prompt_dicts: list[dict]) -> dict:
    rules: list[dict] = []
    for p in prompt_dicts or []:
        ver = str(p.get("version") or "")
        name = str(p.get("name") or "")
        purpose = str(p.get("purpose") or "backtest")
        if purpose not in RULE_PURPOSE_LABELS:
            purpose = "backtest"
        is_standard = ver == "v1.0.0" and "默认" in name
        rules.append({
            "id": f"prompt:{p.get('id')}",
            "prompt_id": p.get("id"),
            "scope": "stock",
            "scope_label": RULE_SCOPE_LABELS["stock"],
            "name": name,
            "version": ver,
            "purpose": purpose,
            "purpose_label": RULE_PURPOSE_LABELS[purpose],
            "kind": "standard" if is_standard else "custom",
            "is_standard": is_standard,
            "readonly": is_standard,
            "status": "active" if p.get("is_active") else str(p.get("status") or "draft"),
            "summary": "标准规则（锁定）：现行个股分析规则，不直接修改；可克隆为新版本。" if is_standard else "自建 / 历史个股规则，可在规则管理中维护。",
            "model_name": p.get("model_name") or "",
            "temperature": p.get("temperature"),
            "top_p": p.get("top_p"),
            "max_tokens": p.get("max_tokens"),
            "web_search": bool(p.get("web_search")),
            "deep_think": bool(p.get("deep_think")),
            "report_count": int(p.get("report_count") or 0),
            "updated_at": p.get("updated_at") or "",
            "template": p.get("template") or "",
        })
    for r in READONLY_RULES:
        purpose = str(r.get("purpose") or "live")
        rules.append({
            **r,
            "purpose": purpose,
            "purpose_label": RULE_PURPOSE_LABELS.get(purpose, purpose),
            "scope_label": RULE_SCOPE_LABELS.get(r["scope"], r["scope"]),
        })
    order = {"stock": 0, "selection": 1, "holdings": 2}
    rules.sort(key=lambda r: (0 if r.get("purpose") in ("backtest", "both") else 1, order.get(r["scope"], 9), 0 if r.get("is_standard") else 1, r.get("name") or ""))
    return {
        "rules": rules,
        "scope_labels": RULE_SCOPE_LABELS,
        "purpose_labels": RULE_PURPOSE_LABELS,
        "placeholders": {},
    }
