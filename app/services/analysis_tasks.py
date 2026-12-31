# -*- coding: utf-8 -*-
"""行业先判分析任务（只读真源；文件型任务账本 + 提交校验门 + 机械对比）。

工具本身不调用模型 API：外部 agent/AI 负责分组预检、行业选优与个股判定；
本服务负责：

- ``create_task_plan``：按清单 + 申万行业生成「分组计划」（每行业 1 个轻量行业选优对话，
  入选行业最多 2 个个股判定对话；单对话默认 2 只、上限 3 只）。
- ``submit_task``：校验并锁定任务（锁盘哈希），不合格直接拒绝（不静默丢数据）。
- ``compare_tasks``：只比较已锁定任务，机械计算共同标的的分数/判定/名次变化；跳过不算 0。
- ``list_tasks / load_task / delete_task``：报告中心读写。

落盘：``APP_DATA_DIR/tasks/task_<id>.json``（测试/隔离实例不碰项目 data/）。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from app.services.report_export import _data_root
from app.utils import calendar_today

TASK_ID_RE = re.compile(r"^[A-Za-z0-9_\-]+$")
MAX_TASK_BYTES = 8 * 1024 * 1024
SCOPES = ("stock", "selection")
VERDICTS = ("看好", "中性", "回避")
STOCK_STATUSES = ("已判定", "行业跳过", "未入选", "待补数据")
DEFAULT_FLOW = {
    "id": "industry_first",
    "name": "行业选优 → 个股判定",
    "params": {
        "per_dialog_max": 3,
        "per_dialog_default": 2,
        "max_dialogs_per_industry": 2,
        "max_industries": 8,
        "max_dialogs": 12,
        "quotas": {"看好": 2, "中性": 1, "回避": 0},
        "skip_verdicts": ["回避"],
        "industry_dialog_per_industry": 1,
    },
}
FLOW_PRESETS = [
    DEFAULT_FLOW,
    {
        "id": "industry_all",
        "name": "行业全量直判",
        "params": {
            **DEFAULT_FLOW["params"],
            "max_industries": 99,
            "max_dialogs": 99,
            "skip_verdicts": [],
        },
    },
]


def tasks_dir() -> Path:
    p = _data_root() / "tasks"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _check_task_id(task_id: str) -> str:
    tid = str(task_id or "").strip()
    if not TASK_ID_RE.match(tid):
        raise ValueError("分析任务不存在")
    return tid


def _task_path(task_id: str) -> Path:
    return tasks_dir() / f"task_{_check_task_id(task_id)}.json"


def _read_task_file(path: Path, task_id: str) -> dict:
    if path.stat().st_size > MAX_TASK_BYTES:
        raise ValueError(f"任务文件过大（>{MAX_TASK_BYTES // 1024 // 1024}MB）")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError("任务文件格式不正确（无法解析为 JSON）") from exc
    if not isinstance(data, dict):
        raise ValueError("任务文件格式不正确（应为 JSON 对象）")
    data.setdefault("task_id", task_id)
    return data


def _summary(task: dict) -> dict:
    sv = task.get("stock_verdicts") or []
    ir = task.get("industry_results") or []
    status_counts = {k: 0 for k in STOCK_STATUSES}
    verdict_counts: dict[str, int] = {}
    scores: list[float] = []
    for row in sv:
        st = row.get("status")
        if st in status_counts:
            status_counts[st] += 1
        if row.get("verdict") and row.get("score") is not None:
            verdict_counts[row["verdict"]] = verdict_counts.get(row["verdict"], 0) + 1
        if isinstance(row.get("score"), (int, float)):
            scores.append(float(row["score"]))
    return {
        "task_id": task.get("task_id"),
        "title": task.get("title") or "",
        "scope": task.get("scope") or "stock",
        "status": task.get("status") or "planned",
        "as_of": task.get("as_of") or "",
        "created_at": task.get("created_at") or "",
        "updated_at": task.get("updated_at") or "",
        "locked_at": task.get("locked_at") or "",
        "locked_hash": task.get("locked_hash") or "",
        "rule": task.get("rule") or {},
        "flow": task.get("flow") or {},
        "list": task.get("list") or {},
        "context": task.get("context") or {},
        "industry_total": len((task.get("plan") or {}).get("industries") or []),
        "industry_done": len(ir),
        "industry_skipped": sum(1 for x in ir if x.get("status") == "skipped"),
        "dialog_count": len(task.get("dialogs") or []),
        "stock_counts": status_counts,
        "judged": status_counts.get("已判定", 0),
        "skipped": status_counts.get("行业跳过", 0),
        "unselected": status_counts.get("未入选", 0),
        "pending_data": status_counts.get("待补数据", 0),
        "verdict_counts": verdict_counts,
        "avg_score": round(sum(scores) / len(scores), 2) if scores else None,
    }


def list_tasks() -> list[dict]:
    d = tasks_dir()
    out: list[dict] = []
    for p in sorted(d.glob("task_*.json"), reverse=True):
        tid = p.stem[len("task_"):]
        if not TASK_ID_RE.match(tid):
            continue
        try:
            data = _read_task_file(p, tid)
        except Exception:
            continue
        out.append(_summary(data))
    out.sort(key=lambda x: (x.get("created_at") or "", x.get("task_id") or ""), reverse=True)
    return out


def load_task(task_id: str) -> dict:
    tid = _check_task_id(task_id)
    p = _task_path(tid)
    if not p.exists() or not p.is_file():
        raise ValueError(f"分析任务不存在：{tid}")
    data = _read_task_file(p, tid)
    data["summary"] = _summary(data)
    return data


def _write_task(task: dict) -> None:
    p = _task_path(task["task_id"])
    p.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")


def _norm_flow_params(raw: dict | None, flow_id: str | None = None) -> dict:
    base = next((f for f in FLOW_PRESETS if f["id"] == (flow_id or (raw or {}).get("id") or "industry_first")), None)
    if base is None:
        raise ValueError("未知流程")
    params = dict(base["params"])
    incoming = dict((raw or {}).get("params") or {})
    for key in ("per_dialog_max", "per_dialog_default", "max_dialogs_per_industry", "max_industries", "max_dialogs"):
        if key in incoming and incoming[key] is not None:
            try:
                params[key] = int(incoming[key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"流程参数 {key} 须为整数") from exc
    if not (1 <= params["per_dialog_max"] <= 3):
        raise ValueError("单对话股票上限只能是 1–3 只")
    if not (1 <= params["per_dialog_default"] <= params["per_dialog_max"]):
        raise ValueError("单对话默认股票数须在 1 到上限之间")
    if not (1 <= params["max_dialogs_per_industry"] <= 6):
        raise ValueError("单行业判定对话上限须在 1–6 之间")
    if params["max_industries"] < 1 or params["max_dialogs"] < 1:
        raise ValueError("行业/对话总预算须 ≥ 1")
    quotas = incoming.get("quotas")
    if isinstance(quotas, dict):
        q = dict(params["quotas"])
        for k in VERDICTS:
            if k in quotas:
                try:
                    v = int(quotas[k])
                except (TypeError, ValueError) as exc:
                    raise ValueError("名额须为整数") from exc
                if v < 0 or v > params["max_dialogs_per_industry"]:
                    raise ValueError(f"{k} 名额须在 0–{params['max_dialogs_per_industry']} 个对话之间")
                q[k] = v
        params["quotas"] = q
    if isinstance(incoming.get("skip_verdicts"), list):
        params["skip_verdicts"] = [str(x) for x in incoming["skip_verdicts"] if str(x) in VERDICTS]
    return {"id": base["id"], "name": base["name"], "params": params}


def _load_industry_map() -> dict[str, str]:
    out: dict[str, str] = {}
    for p in (_data_root() / "stock_industry.csv", Path(__file__).resolve().parents[2] / "data" / "stock_industry.csv"):
        if not p.exists():
            continue
        try:
            import csv

            with p.open("r", encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    code = (row.get("code") or row.get("代码") or "").strip()
                    ind = (row.get("industry") or row.get("行业") or "").strip()
                    if code and ind:
                        out[code] = ind
        except Exception:
            continue
        if out:
            break
    return out


def create_task_plan(
    *,
    title: str,
    scope: str,
    stocks: list[dict],
    rule: dict | None = None,
    flow: dict | None = None,
    list_meta: dict | None = None,
    as_of: str | None = None,
    task_id: str | None = None,
) -> dict:
    """按清单生成「分组计划」任务（未判定；待外部 AI 提交结果）。"""
    if scope not in SCOPES:
        raise ValueError("scope 只能是 stock 或 selection")
    clean_stocks: list[dict] = []
    seen: set[str] = set()
    imap = _load_industry_map()
    for s in stocks or []:
        code = str((s or {}).get("code") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        norm = code.upper()
        clean_stocks.append({
            "code": code,
            "name": str((s or {}).get("name") or "").strip(),
            "industry": str((s or {}).get("industry") or imap.get(code) or imap.get(norm) or "未知").strip() or "未知",
        })
    if not clean_stocks:
        raise ValueError("清单为空，无法创建分析任务")
    clean_flow = _norm_flow_params(flow)
    params = clean_flow["params"]
    today = (as_of or calendar_today().isoformat())[:10]
    created = _utcnow()
    tid = task_id or f"{today.replace('-', '')}_{int(datetime.now(timezone.utc).timestamp())}"
    if not TASK_ID_RE.match(tid):
        raise ValueError("任务编号只能包含字母、数字、下划线和连字符")
    if _task_path(tid).exists():
        raise ValueError("任务编号已存在")

    by_ind: dict[str, list[dict]] = {}
    for s in clean_stocks:
        by_ind.setdefault(s["industry"], []).append({"code": s["code"], "name": s["name"]})
    industries = []
    for ind, arr in sorted(by_ind.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        industries.append({
            "industry": ind,
            "count": len(arr),
            "stocks": arr,
            "planned_industry_dialogs": int(params.get("industry_dialog_per_industry", 1)),
            "max_judgment_dialogs": int(params["max_dialogs_per_industry"]),
            "max_judgment_stocks": int(params["max_dialogs_per_industry"]) * int(params["per_dialog_max"]),
        })
    codes_sorted = sorted(s["code"] for s in clean_stocks)
    ctx_payload = json.dumps({"codes": codes_sorted, "as_of": today, "industry": {s["code"]: s["industry"] for s in clean_stocks}}, ensure_ascii=False, sort_keys=True)
    ctx_hash = hashlib.sha256(ctx_payload.encode("utf-8")).hexdigest()[:16]
    rule_clean = {
        "id": (rule or {}).get("id"),
        "name": str((rule or {}).get("name") or "数据约束对抗分析"),
        "version": str((rule or {}).get("version") or "v1.0.0"),
        "scope": "stock",
    }
    task = {
        "schema_version": "1.0",
        "task_id": tid,
        "title": (title or "").strip() or f"{today} 行业先判任务",
        "scope": scope,
        "status": "planned",
        "as_of": today,
        "created_at": created,
        "updated_at": created,
        "rule": rule_clean,
        "flow": clean_flow,
        "list": {
            "id": (list_meta or {}).get("id"),
            "name": str((list_meta or {}).get("name") or "自选清单"),
            "count": len(clean_stocks),
        },
        "context": {
            "hash": ctx_hash,
            "as_of": today,
            "kind": "list_industry_snapshot",
            "note": "清单代码 + 申万行业映射（任务计划阶段）；逐股证据包由执行分析的其他 AI 按数据截止日生成。",
        },
        "plan": {"industries": industries},
        "industry_results": [],
        "dialogs": [],
        "stock_verdicts": [],
        "locked_at": "",
        "locked_hash": "",
    }
    _write_task(task)
    return load_task(tid)


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def submit_task(payload: dict) -> dict:
    """校验并锁定任务；不合法返回 ValueError（含全部 errors）。"""
    payload = payload if isinstance(payload, dict) else {}
    tid = str(payload.get("task_id") or "").strip()
    if not tid:
        raise ValueError("缺少 task_id")
    existing = load_task(tid)
    if existing.get("status") == "locked":
        raise ValueError("任务已锁定，不能覆盖；请新建任务或另开对照任务")
    errors: list[str] = []
    flow = existing.get("flow") or {}
    params = flow.get("params") or DEFAULT_FLOW["params"]
    per_max = int(params.get("per_dialog_max") or 3)
    max_ind_dialogs = int(params.get("max_dialogs_per_industry") or 2)
    max_industries = int(params.get("max_industries") or 8)
    max_dialogs = int(params.get("max_dialogs") or 12)
    quotas = params.get("quotas") or DEFAULT_FLOW["params"]["quotas"]
    skip_verdicts = set(params.get("skip_verdicts") or ["回避"])
    plan_inds = ((existing.get("plan") or {}).get("industries") or [])
    plan_by_ind = {x["industry"]: {s["code"] for s in x.get("stocks", [])} for x in plan_inds}
    ind_codes = {x["industry"]: {s["code"] for s in x.get("stocks", [])} for x in plan_inds}

    ir_raw = payload.get("industry_results")
    if not isinstance(ir_raw, list):
        ir_raw = []
        errors.append("industry_results 须为数组（每个计划行业一条）")
    industry_results: list[dict] = []
    seen_inds: set[str] = set()
    for i, raw in enumerate(ir_raw):
        if not isinstance(raw, dict):
            errors.append(f"industry_results[{i}] 须为对象")
            continue
        ind = str(raw.get("industry") or "").strip()
        if ind not in plan_by_ind:
            errors.append(f"industry_results[{i}] 行业不在任务计划内：{ind or '空'}")
            continue
        if ind in seen_inds:
            errors.append(f"行业重复：{ind}")
            continue
        seen_inds.add(ind)
        verdict = str(raw.get("verdict") or "").strip()
        if verdict not in VERDICTS:
            errors.append(f"{ind}：行业判断须为 看好/中性/回避")
        score = raw.get("score")
        if not _is_number(score) or not (0 <= float(score) <= 100):
            errors.append(f"{ind}：行业分须为 0–100 的数字")
            score = None
        slots_limit = int(quotas.get(verdict, 0)) if verdict in VERDICTS else 0
        if verdict in skip_verdicts:
            slots_limit = 0
        slots = raw.get("slots", slots_limit)
        if not isinstance(slots, int) or isinstance(slots, bool) or slots < 0:
            errors.append(f"{ind}：slots 须为非负整数")
            slots = slots_limit
        if slots > slots_limit:
            errors.append(f"{ind}：{verdict} 名额最多 {slots_limit} 个对话，收到 {slots}")
        selected_raw = raw.get("selected_codes") or []
        selected: list[str] = []
        if not isinstance(selected_raw, list):
            errors.append(f"{ind}：selected_codes 须为数组")
        else:
            for c in selected_raw:
                cs = str(c or "").strip()
                if cs and cs not in selected:
                    selected.append(cs)
                if cs and cs not in ind_codes[ind]:
                    errors.append(f"{ind}：入选股票 {cs} 不在该行业计划清单内")
        if len(selected) > slots * per_max:
            errors.append(f"{ind}：入选 {len(selected)} 只超过名额允许的 {slots * per_max} 只（{slots} 个对话 × 单对话上限 {per_max}）")
        industry_results.append({
            "industry": ind,
            "verdict": verdict,
            "score": round(float(score), 2) if _is_number(score) else None,
            "rationale": str(raw.get("rationale") or "").strip(),
            "risks": str(raw.get("risks") or "").strip(),
            "data_gaps": str(raw.get("data_gaps") or "").strip(),
            "slots": slots,
            "selected_codes": selected,
            "status": "skipped" if (verdict in skip_verdicts or slots == 0) else "judged",
            "skip_reason": str(raw.get("skip_reason") or "").strip(),
        })
    missing_inds = sorted(set(plan_by_ind) - seen_inds)
    if missing_inds:
        errors.append("缺少行业结果：" + "、".join(missing_inds[:8]) + ("…" if len(missing_inds) > 8 else ""))
    judged_inds = [x for x in industry_results if x["status"] != "skipped"]
    if len(judged_inds) > max_industries:
        errors.append(f"进入个股判定的行业 {len(judged_inds)} 个，超过总预算 {max_industries} 个；请将多余标为回避/跳过")

    dl_raw = payload.get("dialogs")
    if not isinstance(dl_raw, list):
        dl_raw = []
        errors.append("dialogs 须为数组")
    dialogs: list[dict] = []
    seen_dialog_ids: set[str] = set()
    judgment_codes: dict[str, str] = {}
    judgment_count_by_ind: dict[str, int] = {}
    for i, raw in enumerate(dl_raw):
        if not isinstance(raw, dict):
            errors.append(f"dialogs[{i}] 须为对象")
            continue
        did = str(raw.get("dialog_id") or "").strip()
        if not did:
            errors.append(f"dialogs[{i}] 缺少 dialog_id")
        elif did in seen_dialog_ids:
            errors.append(f"dialog_id 重复：{did}")
        seen_dialog_ids.add(did)
        kind = str(raw.get("kind") or "judgment").strip()
        if kind not in ("industry", "judgment"):
            errors.append(f"{did or 'dialogs[' + str(i) + ']'}：kind 只能是 industry 或 judgment")
        ind = str(raw.get("industry") or "").strip()
        if ind not in ind_codes:
            errors.append(f"{did or i}：行业不在任务计划内：{ind or '空'}")
        codes = raw.get("codes") or []
        if not isinstance(codes, list):
            codes = []
            errors.append(f"{did or i}：codes 须为数组")
        codes = [str(c or "").strip() for c in codes if str(c or "").strip()]
        if len(set(codes)) != len(codes):
            errors.append(f"{did or i}：codes 有重复")
        for c in codes:
            if ind in ind_codes and c not in ind_codes[ind]:
                errors.append(f"{did or i}：股票 {c} 不在行业 {ind} 的计划清单内")
        if kind == "judgment":
            if not (1 <= len(codes) <= per_max):
                errors.append(f"{did or i}：个股判定对话须 1–{per_max} 只，收到 {len(codes)} 只")
            judgment_count_by_ind[ind] = judgment_count_by_ind.get(ind, 0) + 1
            for c in codes:
                if c in judgment_codes:
                    errors.append(f"股票 {c} 出现在多个判定对话（{judgment_codes[c]} 与 {did}）")
                judgment_codes[c] = did or f"dialogs[{i}]"
        dialogs.append({
            "dialog_id": did,
            "kind": kind,
            "industry": ind,
            "title": str(raw.get("title") or "").strip() or (ind if kind == "industry" else f"{ind} · 个股判定"),
            "codes": codes,
            "rule_version": str(raw.get("rule_version") or (existing.get("rule") or {}).get("version") or ""),
            "status": str(raw.get("status") or "completed").strip() or "completed",
            "report_markdown": str(raw.get("report_markdown") or ""),
        })
    for ind, n in judgment_count_by_ind.items():
        if n > max_ind_dialogs:
            errors.append(f"{ind}：个股判定对话 {n} 个，超过单行业上限 {max_ind_dialogs} 个")
    total_judgment = sum(1 for d in dialogs if d["kind"] == "judgment")
    if total_judgment > max_dialogs:
        errors.append(f"个股判定对话共 {total_judgment} 个，超过总预算 {max_dialogs} 个")
    # 行业结果名额 vs 实际判定对话
    ir_by_ind = {x["industry"]: x for x in industry_results}
    for ind, x in ir_by_ind.items():
        n = judgment_count_by_ind.get(ind, 0)
        if n > x["slots"]:
            errors.append(f"{ind}：实际判定对话 {n} 个超过名额 {x['slots']} 个")
        if x["status"] == "skipped" and n > 0:
            errors.append(f"{ind}：行业已跳过（{x['verdict']}）但仍有个股判定对话")
        dlg_codes = {c for d in dialogs if d["kind"] == "judgment" and d["industry"] == ind for c in d["codes"]}
        if x["status"] != "skipped" and dlg_codes != set(x["selected_codes"]):
            errors.append(f"{ind}：selected_codes 与判定对话里的股票不一致（应为判定对话覆盖的股票）")

    sv_raw = payload.get("stock_verdicts")
    if not isinstance(sv_raw, list):
        sv_raw = []
        errors.append("stock_verdicts 须为数组（清单内每只股票一条）")
    stock_verdicts: list[dict] = []
    seen_codes: set[str] = set()
    all_codes = {s["code"] for ind in plan_inds for s in ind.get("stocks", [])}
    for i, raw in enumerate(sv_raw):
        if not isinstance(raw, dict):
            errors.append(f"stock_verdicts[{i}] 须为对象")
            continue
        code = str(raw.get("code") or "").strip()
        if code not in all_codes:
            errors.append(f"stock_verdicts[{i}]：股票 {code or '空'} 不在任务清单内")
            continue
        if code in seen_codes:
            errors.append(f"stock_verdicts 股票重复：{code}")
            continue
        seen_codes.add(code)
        ind = next((x["industry"] for x in plan_inds if code in {s["code"] for s in x.get("stocks", [])}), "")
        name = next((s["name"] for x in plan_inds for s in x.get("stocks", []) if s["code"] == code), "")
        st = str(raw.get("status") or "").strip()
        if st not in STOCK_STATUSES:
            errors.append(f"{code}：状态须为 已判定/行业跳过/未入选/待补数据")
        if st == "已判定":
            if code not in judgment_codes:
                errors.append(f"{code}：状态为已判定，但不在任何个股判定对话里")
            verdict = str(raw.get("verdict") or "").strip()
            score = raw.get("score")
            if not verdict:
                errors.append(f"{code}：已判定缺少 verdict")
            if not _is_number(score) or not (0 <= float(score) <= 100):
                errors.append(f"{code}：已判定 score 须为 0–100 数字")
            if not str(raw.get("one_line") or "").strip():
                errors.append(f"{code}：已判定缺少一句话理由 one_line")
        elif st == "行业跳过":
            if code in judgment_codes:
                errors.append(f"{code}：标为行业跳过但出现在判定对话里")
        stock_verdicts.append({
            "code": code,
            "name": str(raw.get("name") or name).strip(),
            "industry": ind,
            "status": st,
            "verdict": str(raw.get("verdict") or "").strip(),
            "score": round(float(raw["score"]), 2) if _is_number(raw.get("score")) else None,
            "one_line": str(raw.get("one_line") or "").strip(),
            "risks": str(raw.get("risks") or "").strip(),
            "dialog_id": str(raw.get("dialog_id") or judgment_codes.get(code) or "").strip(),
        })
    missing_codes = sorted(all_codes - seen_codes)
    if missing_codes:
        errors.append("缺少个股结果：" + "、".join(missing_codes[:8]) + ("…" if len(missing_codes) > 8 else ""))
    # 个股状态与行业/对话一致性
    sv_by = {x["code"]: x for x in stock_verdicts}
    for code, st_row in sv_by.items():
        ind = st_row["industry"]
        x = ir_by_ind.get(ind)
        if not x:
            continue
        if x["status"] == "skipped" and st_row["status"] not in ("行业跳过", "未入选"):
            errors.append(f"{code}：所属行业已跳过，状态只能是 行业跳过 或 未入选")
        if x["status"] == "skipped" and st_row["status"] == "行业跳过" and x["verdict"] != "回避" and not x.get("skip_reason"):
            # 中性/看好但名额=0 时也允许，但要有 skip_reason
            errors.append(f"{code}：行业未跳过但名额为 0，需写 skip_reason")
        if x["status"] != "skipped" and code in judgment_codes and st_row["status"] != "已判定":
            errors.append(f"{code}：在个股判定对话里，但状态不是 已判定")
        if x["status"] != "skipped" and code not in judgment_codes and st_row["status"] == "已判定":
            errors.append(f"{code}：状态为已判定但未进入判定对话")
        if x["status"] != "skipped" and code not in judgment_codes and st_row["status"] == "行业跳过":
            errors.append(f"{code}：行业未跳过，不能标 行业跳过")
    if errors:
        raise ValueError("；".join(errors[:20]) + (f"（另有 {len(errors) - 20} 项）" if len(errors) > 20 else ""))

    # lock
    body = {
        "industry_results": industry_results,
        "dialogs": dialogs,
        "stock_verdicts": stock_verdicts,
    }
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    locked_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    now = _utcnow()
    updated = dict(existing)
    updated.update(body)
    updated["status"] = "locked"
    updated["locked_at"] = now
    updated["updated_at"] = now
    updated["locked_hash"] = locked_hash
    _write_task(updated)
    return load_task(tid)


def delete_task(task_id: str) -> dict:
    tid = _check_task_id(task_id)
    task = load_task(tid)
    if task.get("status") == "locked":
        raise ValueError("已锁定的任务不能删除（保留审计）；可新建任务")
    p = _task_path(tid)
    if p.exists():
        p.unlink()
    return {"ok": True, "task_id": tid}


def compare_tasks(a_id: str, b_id: str) -> dict:
    """机械对比两份已锁定任务（共同标的；跳过不算 0 分）。"""
    a = load_task(a_id)
    b = load_task(b_id)
    if a.get("status") != "locked" or b.get("status") != "locked":
        raise ValueError("只能对比已锁定的任务")
    a_sv = {x["code"]: x for x in (a.get("stock_verdicts") or [])}
    b_sv = {x["code"]: x for x in (b.get("stock_verdicts") or [])}
    common = sorted(set(a_sv) & set(b_sv))
    both = [c for c in common if a_sv[c].get("status") == "已判定" and b_sv[c].get("status") == "已判定"]
    rows = []
    for c in common:
        x, y = a_sv[c], b_sv[c]
        dx = x.get("score")
        dy = y.get("score")
        delta = round(float(dy) - float(dx), 2) if _is_number(dx) and _is_number(dy) else None
        rows.append({
            "code": c,
            "name": x.get("name") or y.get("name") or "",
            "industry": x.get("industry") or y.get("industry") or "",
            "status_a": x.get("status"), "status_b": y.get("status"),
            "verdict_a": x.get("verdict") or "", "verdict_b": y.get("verdict") or "",
            "score_a": dx, "score_b": dy, "delta": delta,
            "verdict_changed": bool(x.get("verdict") and y.get("verdict") and x.get("verdict") != y.get("verdict")),
            "one_line_a": x.get("one_line") or "", "one_line_b": y.get("one_line") or "",
        })
    rows.sort(key=lambda r: (r["delta"] is None, -(r["delta"] or 0), r["code"]))
    both_rows = [r for r in rows if r["delta"] is not None]
    deltas = [r["delta"] for r in both_rows]
    up = sum(1 for x in deltas if x > 0)
    down = sum(1 for x in deltas if x < 0)
    flat = sum(1 for x in deltas if x == 0)
    verdict_changed = sum(1 for r in rows if r["verdict_changed"])
    # 行业级聚合（共同标的的已判定行）
    ind_map: dict[str, dict] = {}
    for r in both_rows:
        ind = r["industry"] or "未知"
        g = ind_map.setdefault(ind, {"industry": ind, "n": 0, "delta_sum": 0.0, "up": 0, "down": 0, "verdict_changed": 0})
        g["n"] += 1
        g["delta_sum"] += r["delta"]
        g["up"] += 1 if r["delta"] > 0 else 0
        g["down"] += 1 if r["delta"] < 0 else 0
    for r in rows:
        if r["verdict_changed"]:
            ind = r["industry"] or "未知"
            if ind in ind_map:
                ind_map[ind]["verdict_changed"] += 1
    by_industry = sorted(
        [{**g, "avg_delta": round(g["delta_sum"] / g["n"], 2)} for g in ind_map.values()],
        key=lambda g: (-g["n"], g["industry"]),
    )
    return {
        "a": _summary(a), "b": _summary(b),
        "common_count": len(common),
        "only_a": sorted(set(a_sv) - set(b_sv)),
        "only_b": sorted(set(b_sv) - set(a_sv)),
        "compared_count": len(both_rows),
        "avg_score_a": round(sum(r["score_a"] for r in both_rows) / len(both_rows), 2) if both_rows else None,
        "avg_score_b": round(sum(r["score_b"] for r in both_rows) / len(both_rows), 2) if both_rows else None,
        "avg_delta": round(sum(deltas) / len(deltas), 2) if deltas else None,
        "up": up, "down": down, "flat": flat,
        "verdict_changed": verdict_changed,
        "rows": rows,
        "by_industry": by_industry,
    }
