"""落盘：行情 raw/processed 文本 + AI 完整回复 txt。

目录（项目根下 ``data``）：
- 同一 UTC 日期目录 ``data/{YYYY-MM-DD}/``，其下仅 ``info/``：
  - 处理前/处理后行情 txt；
  - AI 完整分析 txt（与行情同目录，文件名沿用「代码_简称_rid…」风格，与 AI 报告命名一致）。
- 批量结果 CSV：仅写入 ``data/batch_results/*.csv``（与清单导出、报告导出、回测导入共用同一套列；表头为中文，与前端报告表一致）。
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from app.models import Report
from app.utils import utcnow

# 统一结果清单 CSV（批量落盘、快照 API、报告导出、清单导出、回测/筛选解析）
# 列顺序与前端「分析报告」表头一致：代码、名称、信号、评分、置信、版本、时间、状态，并加报告编号、备注。
BATCH_RESULT_CSV_FIELDNAMES = [
    "代码",
    "名称",
    "信号",
    "评分",
    "置信",
    "版本",
    "时间",
    "状态",
    "报告编号",
    "备注",
]

# 读入时：新表头（中文）→ 旧英文键，兼容历史英文表头 CSV。
UNIFIED_CSV_CN_TO_EN: tuple[tuple[str, str], ...] = (
    ("代码", "symbol"),
    ("名称", "name"),
    ("信号", "signal"),
    ("评分", "composite_score"),
    ("置信", "confidence"),
    ("版本", "prompt_version"),
    ("时间", "generated_at"),
    ("状态", "status"),
    ("报告编号", "report_id"),
    ("备注", "user_note"),
)


def normalize_csv_row_keys(row: dict[str, str | None]) -> dict[str, str]:
    """DictReader 行：统一键名（小写、去 BOM），便于多来源 CSV 互操作。"""
    out: dict[str, str] = {}
    for k, v in row.items():
        if k is None:
            continue
        nk = str(k).strip().lower().lstrip("\ufeff").strip('"')
        out[nk] = ("" if v is None else str(v)).strip()
    return out


def unify_csv_row_for_read(row: dict[str, str | None]) -> dict[str, str]:
    """normalize 后回填英文键，便于解析逻辑同时支持中文表头与历史英文表头。"""
    r = normalize_csv_row_keys(row)
    for cn, en in UNIFIED_CSV_CN_TO_EN:
        cv = (r.get(cn) or "").strip()
        if cv and not (r.get(en) or "").strip():
            r[en] = cv
    return r


def unified_result_csv_header_row(first_row_cells: list[str]) -> bool:
    """首行是否为统一清单表头（英文 symbol/stock_code 或中文 代码）。"""
    n = [c.strip().lower().lstrip("\ufeff").strip('"') for c in first_row_cells]
    return "symbol" in n or "stock_code" in n or "代码" in n


def render_unified_result_csv(rows: list[dict[str, object]]) -> str:
    """UTF-8 BOM + 表头，与批量结果文件一致。"""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=BATCH_RESULT_CSV_FIELDNAMES, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return "\ufeff" + buf.getvalue()


def batch_result_csv_row(report: Report) -> dict[str, object]:
    """单条 Report 对应一行批量结果 CSV（与前端分析报告列顺序、中文表头一致）。"""
    score = None
    if report.parsed_payload and isinstance(report.parsed_payload, dict):
        score = report.parsed_payload.get("composite_score")
    gen = report.generated_at.isoformat(sep=" ") if report.generated_at else ""
    return {
        "代码": report.stock.code if report.stock else "",
        "名称": report.stock.name if report.stock else "",
        "信号": report.signal or "",
        "评分": score if score is not None else "",
        "置信": report.confidence if report.confidence is not None else "",
        "版本": report.prompt_version.version if report.prompt_version else "",
        "时间": gen,
        "状态": report.status,
        "报告编号": report.id,
        "备注": report.user_note or "",
    }


def unified_csv_row_stock_only(code: str, name: str) -> dict[str, object]:
    """清单中尚无报告时的占位行（回测可按代码解析最新报告）。"""
    return {
        "代码": code,
        "名称": name or "",
        "信号": "",
        "评分": "",
        "置信": "",
        "版本": "",
        "时间": "",
        "状态": "",
        "报告编号": "",
        "备注": "",
    }


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _safe_name_segment(name: str, max_len: int = 48) -> str:
    """文件名用：去掉路径非法字符，保留中文等可读字符。"""
    t = re.sub(r'[/\\:*?"<>|]', "_", (name or "").strip())
    t = re.sub(r"\s+", "_", t)
    return (t[:max_len] or "未命名").strip("_") or "未命名"


def _archive_info_dir() -> Path:
    """当日归档根：``data/{YYYY-MM-DD}/info/``（行情与 AI 文本共用同一日期、同一 info 目录）。"""
    day = utcnow().strftime("%Y-%m-%d")
    p = _project_root() / "data" / day / "info"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _stock_file_basename(stock_code: str, stock_name: str, report_id: int) -> str:
    """与 AI 报告文件名共用前缀：``{代码}_{简称}_rid{id}``。"""
    code_seg = str(stock_code or "").strip()
    slug = _safe_name_segment(stock_name, 48)
    return f"{code_seg}_{slug}_rid{int(report_id)}"


def _score_segment_for_filename(composite_score: int | float | None) -> str:
    """得分片段，写入文件名（含「分」便于肉眼识别）。"""
    if composite_score is None:
        return "无得分"
    try:
        v = float(composite_score)
        if abs(v - round(v)) < 1e-9:
            return f"{int(round(v)):03d}分"
        s = str(v).strip().replace(".", "点")[:12]
        return f"{s}分" if s else "无得分"
    except (TypeError, ValueError):
        return "无得分"


def write_market_io_files(
    report_id: int,
    stock_code: str,
    stock_name: str,
    raw_text: str,
    processed_text: str,
) -> dict[str, str]:
    """写入处理前、处理后的行情文本（路径键仍为 raw / processed 供 API 兼容）。"""
    d = _archive_info_dir()
    base = _stock_file_basename(stock_code, stock_name, report_id)
    raw_path = d / f"{base}_处理前行情.txt"
    proc_path = d / f"{base}_处理后行情.txt"
    raw_path.write_text(raw_text or "", encoding="utf-8")
    proc_path.write_text(processed_text or "", encoding="utf-8")
    return {"raw": str(raw_path), "processed": str(proc_path)}


def write_analysis_result_txt(
    report_id: int,
    stock_code: str,
    stock_name: str,
    composite_score: int | float | None,
    full_response: str,
) -> str:
    """AI 完整回复 txt。与行情同目录 ``data/{YYYY-MM-DD}/info/``；文件名前缀与行情一致并含得分段。"""
    out_dir = _archive_info_dir()
    base = _stock_file_basename(stock_code, stock_name, report_id)
    score_part = _score_segment_for_filename(composite_score)
    fn = f"{base}_{score_part}_AI分析.txt"
    out_path = out_dir / fn
    out_path.write_text(full_response or "", encoding="utf-8")
    return str(out_path)
