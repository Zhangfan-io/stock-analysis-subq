"""统一清单 CSV：解析与渲染（与批量/导出/导入一致）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.report_export import BATCH_RESULT_CSV_FIELDNAMES, render_unified_result_csv, unified_csv_row_stock_only, unify_csv_row_for_read
from app.services.stock_service import StockService


def test_render_unified_csv_field_order():
    row = unified_csv_row_stock_only("600000", "浦发银行")
    text = render_unified_result_csv([row])
    header = text.lstrip("\ufeff").splitlines()[0]
    assert header == ",".join(BATCH_RESULT_CSV_FIELDNAMES)


def test_unify_csv_row_fills_legacy_keys_from_chinese_headers():
    row = unify_csv_row_for_read({"代码": "600000", "名称": "浦发银行", "报告编号": "42"})
    assert row["symbol"] == "600000"
    assert row["name"] == "浦发银行"
    assert row["report_id"] == "42"


def test_parse_stock_rows_unified_then_legacy():
    svc = StockService()
    unified = (
        "代码,名称,信号,评分,置信,版本,时间,状态,报告编号,备注\n"
        "600000,浦发银行,持有,50,0.5,v1,2026-01-01,completed,1,\n"
    )
    assert svc._parse_stock_import_rows(unified) == [("600000", "浦发银行")]
    legacy_unified = (
        "symbol,name,composite_score,signal,confidence,status,report_id,"
        "prompt_version,generated_at,user_note\n"
        "600000,浦发银行,50,持有,0.5,completed,1,v1,2026-01-01,\n"
    )
    assert svc._parse_stock_import_rows(legacy_unified) == [("600000", "浦发银行")]
    legacy = "600001,甲公司\n600002,乙公司\n"
    assert svc._parse_stock_import_rows(legacy) == [("600001", "甲公司"), ("600002", "乙公司")]
