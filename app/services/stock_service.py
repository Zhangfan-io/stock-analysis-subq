from __future__ import annotations

import csv
import io
from pathlib import Path

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models import Report, Stock, StockList, StockListItem
from app.services.report_export import (
    batch_result_csv_row,
    render_unified_result_csv,
    unified_csv_row_stock_only,
    unified_result_csv_header_row,
    unify_csv_row_for_read,
)


class StockService:
    def list_stocks(self, db: Session, search: str | None = None) -> list[Stock]:
        stmt = select(Stock).order_by(Stock.code)
        if search:
            like = f"%{search.strip()}%"
            stmt = stmt.where((Stock.code.like(like)) | (Stock.name.like(like)))
        return list(db.scalars(stmt).all())

    def import_from_text(
        self,
        db: Session,
        content: str,
        list_name: str | None,
        description: str | None,
        list_id: int | None = None,
        append_to_list: bool = False,
    ) -> dict:
        rows = self._parse_stock_import_rows(content)
        return self._import_code_name_rows(
            db, rows, list_name=list_name, description=description, list_id=list_id, append_to_list=append_to_list
        )

    def _import_code_name_rows(
        self,
        db: Session,
        rows: list[tuple[str, str]],
        *,
        list_name: str | None,
        description: str | None = None,
        list_id: int | None = None,
        append_to_list: bool = False,
    ) -> dict:
        stock_ids = []
        created = 0
        for code, name in rows:
            stock = db.scalar(select(Stock).where(Stock.code == code))
            if stock is None:
                stock = Stock(code=code, name=name)
                db.add(stock)
                db.flush()
                created += 1
            else:
                stock.name = name or stock.name
            stock_ids.append(stock.id)
        if list_id and stock_ids:
            added = self.add_stocks_to_list(db, list_id, stock_ids)
            db.commit()
            return {"created": created, "total": len(stock_ids), "list_id": list_id, "added_to_list": added}
        if list_name and stock_ids:
            if append_to_list:
                existing_list = db.scalar(select(StockList).where(StockList.name == list_name))
                if existing_list is not None:
                    added = self.add_stocks_to_list(db, existing_list.id, stock_ids)
                    db.commit()
                    return {"created": created, "total": len(stock_ids), "list_id": existing_list.id, "added_to_list": added}
            self.create_list(db, list_name, stock_ids, description=description, source="import")
        db.commit()
        return {"created": created, "total": len(stock_ids)}

    def import_from_file(self, db: Session, filename: str, file_bytes: bytes, list_name: str | None) -> dict:
        suffix = Path(filename).suffix.lower()
        if suffix in {".xlsx", ".xls"}:
            frame = pd.read_excel(io.BytesIO(file_bytes))
        else:
            frame = pd.read_csv(io.BytesIO(file_bytes))
        frame = frame.fillna("")
        rows = self._dataframe_to_code_name_rows(frame)
        return self._import_code_name_rows(db, rows, list_name=list_name, description="文件导入")

    def create_list(self, db: Session, name: str, stock_ids: list[int], description: str | None, source: str) -> StockList:
        stock_list = db.scalar(select(StockList).where(StockList.name == name))
        if stock_list is None:
            stock_list = StockList(name=name, description=description, source=source)
            db.add(stock_list)
            db.flush()
        else:
            stock_list.description = description
            stock_list.source = source
            stock_list.items.clear()
            db.flush()
        for stock_id in dict.fromkeys(stock_ids):
            stock_list.items.append(StockListItem(stock_id=stock_id))
        db.commit()
        db.refresh(stock_list)
        return stock_list

    def add_stocks_to_list(self, db: Session, list_id: int, stock_ids: list[int]) -> int:
        stock_list = db.get(StockList, list_id)
        if stock_list is None:
            raise ValueError("股票列表不存在")
        existing = {item.stock_id for item in stock_list.items}
        added = 0
        for stock_id in dict.fromkeys(stock_ids):
            if stock_id in existing:
                continue
            db.add(StockListItem(stock_list_id=list_id, stock_id=stock_id))
            existing.add(stock_id)
            added += 1
        db.flush()
        return added

    def list_lists(self, db: Session) -> list[StockList]:
        stmt = select(StockList).options(joinedload(StockList.items).joinedload(StockListItem.stock)).order_by(StockList.updated_at.desc())
        return list(db.scalars(stmt).unique().all())

    def filter_from_reports(
        self,
        db: Session,
        name: str,
        signal: str | None,
        min_confidence: float | None,
        min_score: float | None,
        prompt_version_id: int | None,
        report_ids: list[int] | None = None,
    ) -> StockList:
        stmt = select(Report).options(joinedload(Report.stock)).order_by(Report.generated_at.desc())
        if report_ids:
            stmt = stmt.where(Report.id.in_(report_ids))
        if signal:
            stmt = stmt.where(Report.signal == signal)
        if min_confidence is not None:
            stmt = stmt.where(Report.confidence >= min_confidence)
        if min_score is not None:
            stmt = stmt.where(Report.parsed_payload["composite_score"].as_float() >= min_score)
        if prompt_version_id:
            stmt = stmt.where(Report.prompt_version_id == prompt_version_id)

        seen_codes = set()
        stock_ids = []
        for report in db.scalars(stmt).all():
            if report.stock.code in seen_codes:
                continue
            seen_codes.add(report.stock.code)
            stock_ids.append(report.stock_id)

        return self.create_list(db, name=name, stock_ids=stock_ids, description="来自分析结果文件筛选", source="analysis_filter")

    def export_list_csv(self, db: Session, stock_list_id: int) -> str:
        stock_list = db.scalar(
            select(StockList).options(joinedload(StockList.items).joinedload(StockListItem.stock)).where(StockList.id == stock_list_id)
        )
        if stock_list is None:
            raise ValueError("股票列表不存在")
        out_rows: list[dict[str, object]] = []
        for item in stock_list.items:
            stock = item.stock
            if stock is None:
                continue
            report = db.scalar(
                select(Report)
                .options(joinedload(Report.stock), joinedload(Report.prompt_version))
                .where(Report.stock_id == stock.id)
                .order_by(Report.generated_at.desc())
                .limit(1)
            )
            if report is not None:
                out_rows.append(batch_result_csv_row(report))
            else:
                out_rows.append(unified_csv_row_stock_only(stock.code, stock.name or ""))
        return render_unified_result_csv(out_rows)

    def stats(self, db: Session) -> dict:
        return {
            "stock_count": db.scalar(select(func.count()).select_from(Stock)) or 0,
            "list_count": db.scalar(select(func.count()).select_from(StockList)) or 0,
        }

    def _parse_stock_import_rows(self, content: str) -> list[tuple[str, str]]:
        text = (content or "").strip()
        if not text:
            return []
        first_r = csv.reader(io.StringIO(text.splitlines()[0].strip()))
        try:
            first_cells = next(first_r)
        except StopIteration:
            return []
        if unified_result_csv_header_row(first_cells):
            reader = csv.DictReader(io.StringIO(text))
            out: list[tuple[str, str]] = []
            for raw in reader:
                row = unify_csv_row_for_read(raw)
                code = (row.get("symbol") or row.get("stock_code") or row.get("code") or "").strip()
                if not code:
                    continue
                name = (row.get("name") or row.get("stock_name") or "").strip() or code
                out.append((code, name))
            return self._dedupe_code_name_preserve_order(out)
        return self._parse_csv_text_no_header(text)

    def _parse_csv_text_no_header(self, content: str) -> list[tuple[str, str]]:
        reader = csv.reader(io.StringIO(content.strip()))
        rows = []
        for row in reader:
            cleaned = [cell.strip() for cell in row if cell and cell.strip()]
            if not cleaned:
                continue
            code = cleaned[0]
            name = cleaned[1] if len(cleaned) > 1 else code
            rows.append((code, name))
        return self._dedupe_code_name_preserve_order(rows)

    @staticmethod
    def _dedupe_code_name_preserve_order(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
        seen: set[str] = set()
        out: list[tuple[str, str]] = []
        for code, name in rows:
            if code in seen:
                continue
            seen.add(code)
            out.append((code, name))
        return out

    def _dataframe_to_code_name_rows(self, frame: pd.DataFrame) -> list[tuple[str, str]]:
        col_map: dict[str, str] = {}
        for c in frame.columns:
            col_map[str(c).strip().lower().lstrip("\ufeff")] = str(c)
        sym_col = None
        for key in ("symbol", "stock_code", "code", "代码"):
            if key in col_map:
                sym_col = col_map[key]
                break
        name_col = None
        for key in ("name", "stock_name", "名称"):
            if key in col_map:
                name_col = col_map[key]
                break
        rows: list[tuple[str, str]] = []
        if sym_col is not None:
            for _, row in frame.iterrows():
                code = str(row[sym_col]).strip()
                if not code or code.lower() == "nan":
                    continue
                name = str(row[name_col]).strip() if name_col else code
                if name.lower() == "nan":
                    name = code
                rows.append((code, name if name else code))
            return self._dedupe_code_name_preserve_order(rows)
        for _, row in frame.iterrows():
            values = [str(v).strip() for v in row.tolist() if str(v).strip() and str(v).strip().lower() != "nan"]
            if not values:
                continue
            code = values[0]
            name = values[1] if len(values) > 1 else code
            rows.append((code, name))
        return self._dedupe_code_name_preserve_order(rows)
