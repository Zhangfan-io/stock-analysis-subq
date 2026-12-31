# -*- coding: utf-8 -*-
"""选股评分展示（只读本地快照；不调用模型 API、不写数据库、不生成提醒）。

- 数据文件：``data/watchlist/review_YYYY-MM-DD.json``（由 agent 按价值清单口径评分后写入；
  ``APP_DATA_DIR/watchlist`` 优先，测试/隔离实例不碰项目 data/）。
- 内容：``watchlist``（自选股评分）、``pairs``（A/H 对照）、``top100``（旧全市场 Top100 复核）、
  ``combined``（合并排名）、``report_markdown``（完整报告）。
- 接口：``GET /api/watchlist/reviews``（列表）、``GET /api/watchlist/reviews/{review_id}``（详情）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.services.report_export import _data_root

REVIEW_ID_RE = re.compile(r"^[A-Za-z0-9_\-]+$")
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
EMPTY_HINT = (
    "暂无选股评分数据：请把 agent 产出的 review_YYYY-MM-DD.json 放到 data/watchlist/（"
    "原始 CSV/报告在 a-share-value-screen/output/，由 agent 按价值清单口径评分后导出）"
)


def watchlist_dir() -> Path:
    """落盘目录：``APP_DATA_DIR/watchlist``，否则项目 ``data/watchlist``。"""
    p = _data_root() / "watchlist"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _check_review_id(review_id: str) -> str:
    rid = str(review_id or "").strip()
    if not REVIEW_ID_RE.match(rid):
        raise ValueError("评分记录不存在")
    return rid


def _read_snapshot(path: Path, review_id: str) -> dict:
    if path.stat().st_size > MAX_SNAPSHOT_BYTES:
        raise ValueError(f"评分文件过大（>{MAX_SNAPSHOT_BYTES // 1024 // 1024}MB）")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError("评分文件格式不正确（无法解析为 JSON）") from exc
    if not isinstance(data, dict):
        raise ValueError("评分文件格式不正确（应为 JSON 对象）")
    data.setdefault("id", review_id)
    return data


def _summary_of(data: dict, review_id: str) -> dict:
    s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    return {
        "id": review_id,
        "kind": data.get("kind") or "watchlist",
        "title": data.get("title") or f"选股评分 · {review_id}",
        "as_of": data.get("as_of") or "",
        "generated_at": data.get("generated_at") or "",
        "total": s.get("total"),
        "keep": s.get("keep"),
        "watch": s.get("watch"),
        "reject": s.get("reject"),
        "top100_count": s.get("top100_count"),
    }


def list_reviews() -> list[dict]:
    """列出全部评分快照（按日期倒序，最新在前）；坏文件跳过，不阻塞其它记录。"""
    d = watchlist_dir()
    out: list[dict] = []
    for p in sorted(d.glob("review_*.json"), reverse=True):
        rid = p.stem[len("review_"):]
        if not REVIEW_ID_RE.match(rid):
            continue
        try:
            data = _read_snapshot(p, rid)
        except Exception:
            continue
        out.append(_summary_of(data, rid))
    return out


def load_review(review_id: str | None = None) -> dict:
    """读取一份评分快照；review_id 为空取最新。没有数据 / 找不到时抛 ValueError（找不到含“不存在”→404）。"""
    d = watchlist_dir()
    if review_id is None:
        items = list_reviews()
        if not items:
            raise ValueError(EMPTY_HINT)
        review_id = items[0]["id"]
    rid = _check_review_id(review_id)
    p = d / f"review_{rid}.json"
    if not p.exists() or not p.is_file():
        raise ValueError(f"评分记录不存在：{rid}")
    return _read_snapshot(p, rid)
