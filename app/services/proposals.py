# -*- coding: utf-8 -*-
"""报告提交门（report submit）与提案（proposals）：

- 报告 front-matter v2 = date / model / thesis_status（每只持仓全覆盖）+ 可选 task / proposals / sources；
- ``submit_report`` 校验通过才写 ``data/analysis/report_*.md``，并把 proposals 落库为 pending（同报告重交替换旧 pending）；
- agent 永远不直接改真源：用户 accept 后才调用 AlertService 写 theses / policy（同时写 StrategyRevision，source='agent'）；
  reject 只改状态。采纳后可选择立即 evaluate（目标权重/政策变化会刷新提醒与再平衡清单）。
"""
from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Holding, Proposal, StrategyRevision
from app.services import holdings_analysis as ha
from app.services.alerts import (
    POLICY_CHANGE_KEYS,
    AlertService,
    policy_to_dict,
    thesis_to_dict,
    validate_policy_changes,
)
from app.services.codes import normalize_holding_code
from app.utils import utcnow

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
THESIS_CHANGE_KEYS = ("buy_reason", "sell_conditions", "target_price", "valuation_range", "target_weight")
PROPOSAL_KINDS = ("thesis_update", "policy_update")
PROPOSAL_KIND_LABELS = {"thesis_update": "逻辑档案修改", "policy_update": "投资政策修改"}
PROPOSAL_FIELD_LABELS = {
    "buy_reason": "买入理由", "sell_conditions": "卖出条件（逻辑破坏）", "target_price": "目标价",
    "valuation_range": "估值参考区间", "target_weight": "目标权重（占总资产）",
    "stock_target": "股票目标", "single_stock_cap": "单票上限", "single_stock_cap_multiple": "单票上限倍数",
    "ex_dividend_lookahead_days": "除权提醒提前天数",
}


def _clean_thesis_changes(changes: dict) -> dict:
    bad = [k for k in changes if k not in THESIS_CHANGE_KEYS]
    if bad:
        raise ValueError(f"不支持的字段：{', '.join(bad)}（允许 {', '.join(THESIS_CHANGE_KEYS)}）")
    out: dict = {}
    for k, v in changes.items():
        if k in ("buy_reason", "sell_conditions"):
            out[k] = None if v is None else str(v)
        elif k == "valuation_range":
            out[k] = None if v is None else str(v)[:200]
        elif k == "target_price":
            if v is None:
                out[k] = None
            else:
                v = float(v)
                if v <= 0:
                    raise ValueError("target_price 必须大于 0（不知道可留空）")
                out[k] = round(v, 4)
        elif k == "target_weight":
            if v is None:
                out[k] = None
            else:
                v = float(v)
                if not (0.0 < v <= 1.0):
                    raise ValueError("target_weight 须在 (0, 1] 之间（占总资产比例，如 0.15 = 15%）")
                out[k] = round(v, 6)
    return out


def validate_report_meta(meta: dict, holdings_codes: list[str]) -> tuple[list[str], list[dict], str | None]:
    """校验报告 front-matter：返回 (errors, normalized_proposals, report_date)。"""
    errors: list[str] = []
    if not isinstance(meta, dict) or not meta:
        return ["缺少报告 front-matter（文件开头两行 --- 之间的 JSON：date / model / thesis_status）"], [], None
    d = str(meta.get("date") or "").strip()
    if not DATE_RE.match(d):
        errors.append("front-matter.date 必须是 YYYY-MM-DD")
    model = meta.get("model")
    if not isinstance(model, str) or not model.strip():
        errors.append("front-matter.model 不能为空（写你的 agent/模型名）")
    st = meta.get("thesis_status")
    if not isinstance(st, dict):
        errors.append("front-matter.thesis_status 必须是 {代码: intact|watch|broken|unknown} 对象")
        st = {}
    else:
        for code in holdings_codes:
            if code not in st:
                errors.append(f"thesis_status 缺少持仓 {code}（每只持仓都要给一个状态）")
        for code, v in st.items():
            if code not in holdings_codes:
                errors.append(f"thesis_status 含未知代码 {code}（不是当前持仓）")
            elif str(v).strip().lower() not in ha.THESIS_STATUSES:
                errors.append(f"thesis_status[{code}] 非法：{v!r}（只能是 intact/watch/broken/unknown）")
    raw_props = meta.get("proposals") or []
    if not isinstance(raw_props, list):
        errors.append("front-matter.proposals 必须是数组")
        raw_props = []
    normalized: list[dict] = []
    for i, p in enumerate(raw_props):
        tag = f"proposals[{i}]"
        if not isinstance(p, dict):
            errors.append(f"{tag} 必须是对象")
            continue
        kind = str(p.get("kind") or "").strip()
        if kind not in PROPOSAL_KINDS:
            errors.append(f"{tag}.kind 非法：{kind!r}（只能是 thesis_update / policy_update）")
            continue
        changes = p.get("changes")
        if not isinstance(changes, dict) or not changes:
            errors.append(f"{tag}.changes 必须是非空对象")
            continue
        rationale = str(p.get("rationale") or "").strip()
        if not rationale:
            errors.append(f"{tag}.rationale（为什么建议这么改）不能为空")
        ev = p.get("evidence")
        ev_ok = isinstance(ev, list) and len(ev) > 0 and all(
            (isinstance(x, str) and x.strip()) or (isinstance(x, dict) and len(x) > 0) for x in ev
        )
        if not ev_ok:
            errors.append(f"{tag}.evidence 必须是非空数组（每条写清出处/日期）")
        if not rationale or not ev_ok:
            continue  # 理由/证据缺失的提案不进入 normalized（即使其它字段合法）
        if kind == "thesis_update":
            raw_code = p.get("code")
            try:
                code = normalize_holding_code(raw_code) if raw_code else None
            except Exception:
                code = None
            if not code or code not in holdings_codes:
                errors.append(f"{tag}.code 必须是当前持仓代码（收到 {raw_code!r}）")
                continue
            try:
                c2 = _clean_thesis_changes(changes)
            except (TypeError, ValueError) as exc:
                errors.append(f"{tag}.changes 非法：{exc}")
                continue
            normalized.append({"kind": kind, "code": code, "changes": c2, "rationale": rationale, "evidence": ev})
        else:
            try:
                c2 = validate_policy_changes(changes)
            except (TypeError, ValueError) as exc:
                errors.append(f"{tag}.changes 非法：{exc}")
                continue
            if not c2:
                errors.append(f"{tag}.changes 没有可应用的字段（允许 {', '.join(POLICY_CHANGE_KEYS)}）")
                continue
            normalized.append({"kind": kind, "code": None, "changes": c2, "rationale": rationale, "evidence": ev})
    src = meta.get("sources")
    if src is not None and not isinstance(src, list):
        errors.append("front-matter.sources 必须是数组（可为空）")
    return errors, normalized, (d if DATE_RE.match(d) else None)


def submit_report(db: Session, text: str, *, filename: str | None = None) -> dict:
    """校验并提交报告：写 data/analysis/report_*.md + 提案落库 pending；不合法返回 errors（不落盘、不落库）。"""
    meta, _body = ha.parse_report(text)
    codes = [h.code for h in db.scalars(select(Holding).order_by(Holding.id.asc())).all()]
    errors, proposals, d = validate_report_meta(meta, codes)
    if errors:
        return {"ok": False, "errors": errors}
    if filename:
        name = Path(str(filename).replace("\\", "/")).name
        if not name.endswith(".md"):
            name += ".md"
    else:
        name = f"report_{d}.md"
    try:
        name = ha._check_report_name(name)
    except ValueError as exc:
        return {"ok": False, "errors": [str(exc)]}
    if not name.startswith("report_"):
        return {"ok": False, "errors": ["目标报告文件名须以 report_ 开头（默认 report_<date>.md；也可用 --name report_xxx.md）"]}
    out = ha.analysis_dir() / name
    out.write_text(text.lstrip("\ufeff"), encoding="utf-8")
    # 同报告重交：替换旧的 pending 提案（已处理的保留）
    for old in db.scalars(select(Proposal).where(Proposal.report_name == name, Proposal.status == "pending")).all():
        db.delete(old)
    for p in proposals:
        db.add(Proposal(report_name=name, kind=p["kind"], code=p["code"], changes=p["changes"],
                        rationale=p["rationale"], evidence=p["evidence"], status="pending"))
    db.commit()
    st = {k: str(v).strip().lower() for k, v in (meta.get("thesis_status") or {}).items()}
    return {
        "ok": True, "name": name, "date": d, "thesis_status": st,
        "thesis_status_labels": {k: ha.THESIS_STATUS_LABELS.get(v, v) for k, v in st.items()},
        "proposals_created": len(proposals),
        "path": f"data/analysis/{name}",
    }


def proposal_to_dict(p: Proposal, current: dict | None = None) -> dict:
    out = {
        "id": p.id, "report_name": p.report_name, "kind": p.kind,
        "kind_label": PROPOSAL_KIND_LABELS.get(p.kind, p.kind), "code": p.code,
        "changes": p.changes or {}, "rationale": p.rationale, "evidence": p.evidence or [],
        "status": p.status,
        "created_at": p.created_at.isoformat(sep=" ") if p.created_at else None,
        "decided_at": p.decided_at.isoformat(sep=" ") if p.decided_at else None,
        "decision_note": p.decision_note,
        "field_labels": {k: PROPOSAL_FIELD_LABELS.get(k, k) for k in (p.changes or {})},
    }
    if current is not None:
        out["current"] = {k: current.get(k) for k in (p.changes or {})}
    return out


def revision_to_dict(r: StrategyRevision) -> dict:
    return {
        "id": r.id, "target": r.target, "code": r.code, "changes": r.changes, "snapshot": r.snapshot,
        "source": r.source, "report_name": r.report_name,
        "changed_at": r.changed_at.isoformat(sep=" ") if r.changed_at else None,
    }


class ProposalService:
    """Agent 提案的列表 / 采纳 / 拒绝 + 策略变更历史（依赖 AlertService 应用真源）。"""

    def __init__(self, alert_service: AlertService):
        self.alerts = alert_service

    def _get(self, db: Session, proposal_id: int) -> Proposal:
        p = db.get(Proposal, proposal_id)
        if p is None:
            raise ValueError("提案不存在")
        return p

    def list_proposals(self, db: Session, status: str | None = None) -> list[dict]:
        stmt = select(Proposal).order_by(Proposal.id.desc())
        if status and status != "all":
            stmt = select(Proposal).where(Proposal.status == status).order_by(Proposal.id.desc())
        rows = list(db.scalars(stmt).all())
        tmap = self.alerts.theses_map(db)
        policy = policy_to_dict(self.alerts.get_policy(db))
        out = []
        for p in rows:
            current = None
            if p.status == "pending":
                if p.kind == "thesis_update":
                    t = tmap.get(p.code) or {}
                    # 当前值以 0~1 小数返回，与 changes 同口径；前端 diff 渲染时统一转百分比
                    current = {"buy_reason": t.get("buy_reason"), "sell_conditions": t.get("sell_conditions"),
                               "target_price": t.get("target_price"), "valuation_range": t.get("valuation_range"),
                               "target_weight": t.get("target_weight")}
                else:
                    current = {k: policy.get(k) for k in POLICY_CHANGE_KEYS}
            out.append(proposal_to_dict(p, current))
        return out

    def accept(self, db: Session, proposal_id: int, *, evaluate: bool = True) -> dict:
        p = self._get(db, proposal_id)
        if p.status != "pending":
            raise ValueError("该提案已处理过（只能处理 pending 状态的提案）")
        if p.kind == "thesis_update":
            t = self.alerts.upsert_thesis(db, p.code or "", p.changes or {}, source="agent", report_name=p.report_name)
            applied = thesis_to_dict(t)
        elif p.kind == "policy_update":
            pol = self.alerts.update_policy(db, p.changes or {}, source="agent", report_name=p.report_name)
            applied = policy_to_dict(pol)
        else:
            raise ValueError(f"未知提案类型：{p.kind}")
        p.status = "accepted"
        p.decided_at = utcnow()
        db.commit()
        db.refresh(p)
        eval_res = self.alerts.evaluate(db) if evaluate else None
        return {"proposal": proposal_to_dict(p), "applied": applied, "evaluate": eval_res}

    def reject(self, db: Session, proposal_id: int, note: str | None = None) -> dict:
        p = self._get(db, proposal_id)
        if p.status != "pending":
            raise ValueError("该提案已处理过（只能处理 pending 状态的提案）")
        p.status = "rejected"
        p.decided_at = utcnow()
        p.decision_note = (note or "").strip() or None
        db.commit()
        db.refresh(p)
        return proposal_to_dict(p)

    def list_revisions(self, db: Session, *, code: str | None = None, limit: int = 20) -> list[dict]:
        limit = max(1, min(int(limit or 20), 100))
        stmt = select(StrategyRevision).order_by(StrategyRevision.id.desc()).limit(limit)
        if code:
            c = normalize_holding_code(code)
            stmt = select(StrategyRevision).where(
                StrategyRevision.target == "thesis", StrategyRevision.code == c
            ).order_by(StrategyRevision.id.desc()).limit(limit)
        return [revision_to_dict(r) for r in db.scalars(stmt).all()]
