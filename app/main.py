from __future__ import annotations

import csv
import io
import re
import socket
from datetime import datetime
from pathlib import Path
socket.setdefaulttimeout(8)  # AkShare SSL 挂死时最多等 8 秒

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.database import Base, SessionLocal, engine, get_db
from app.models import BatchJob as BatchJobModel
from app.models import StockListItem
from app.models import Report as ReportModel
from app.models import Stock as StockModel
from app.models import StockList as StockListModel
from app.schemas import (
    BatchAnalyzeRequest,
    FilterListRequest,
    ManualBacktestRequest,
    PromptVersionCreate,
    SingleAnalyzeRequest,
    StockImportText,
    StockListCreate,
)
from app.services.ai_provider import AIProvider
from app.services.analysis_service import AnalysisService
from app.services.backtest_service import BacktestService
from app.services.market_service import MarketDataService
from app.services.prompt_service import PromptService
from app.services.report_export import batch_result_csv_row, render_unified_result_csv, unify_csv_row_for_read
from app.services.stock_service import StockService


settings = get_settings()
templates = Jinja2Templates(directory="app/templates")
prompt_service = PromptService()
stock_service = StockService()
market_service = MarketDataService()
backtest_service = BacktestService(market_service)
analysis_service = AnalysisService(AIProvider(), backtest_service)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    # 增量迁移：补齐历史表结构缺失列
    with engine.connect() as conn:
        try:
            conn.execute(text("ALTER TABLE reports ADD COLUMN user_note TEXT"))
            conn.commit()
        except Exception:
            pass  # 列已存在，忽略
        try:
            conn.execute(text("ALTER TABLE prompt_versions ADD COLUMN web_search BOOLEAN DEFAULT 1"))
            conn.commit()
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE prompt_versions ADD COLUMN deep_think BOOLEAN DEFAULT 1"))
            conn.commit()
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE backtest_results ADD COLUMN benchmark_return_pct FLOAT"))
            conn.commit()
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE backtest_results ADD COLUMN buy_trade_date DATE"))
            conn.commit()
        except Exception:
            pass
    with SessionLocal() as db:
        prompt_service.ensure_default_prompt(db)
    analysis_service.start()
    yield
    analysis_service.stop()


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


def report_to_dict(report):
    composite_score = None
    if report.parsed_payload and isinstance(report.parsed_payload, dict):
        composite_score = report.parsed_payload.get("composite_score")
    return {
        "id": report.id,
        "stock_id": report.stock_id,
        "stock_code": report.stock.code,
        "stock_name": report.stock.name,
        "prompt_version_id": report.prompt_version_id,
        "prompt_version": report.prompt_version.version,
        "status": report.status,
        "signal": report.signal,
        "confidence": report.confidence,
        "composite_score": composite_score,
        "raw_report": report.raw_report,
        "market_snapshot": report.market_snapshot,
        "user_note": report.user_note,
        "error_message": report.error_message,
        "generated_at": report.generated_at.isoformat(sep=" "),
        "market_data_cutoff": report.market_data_cutoff.isoformat(sep=" "),
        "buy_trade_date": report.buy_trade_date.isoformat() if report.buy_trade_date else None,
        "buy_price": report.buy_price,
        "backtests": [
            {
                "id": item.id,
                "holding_period_type": item.holding_period_type,
                "holding_period_value": item.holding_period_value,
                "status": item.status,
                "exit_trade_date": item.exit_trade_date.isoformat() if item.exit_trade_date else None,
                "return_pct": item.return_pct,
            }
            for item in sorted(report.backtests, key=lambda x: (x.holding_period_type, x.holding_period_value))
        ],
    }


def batch_to_dict(batch):
    return {
        "id": batch.id,
        "prompt_version_id": batch.prompt_version_id,
        "prompt_version": batch.prompt_version.version if getattr(batch, "prompt_version", None) else str(batch.prompt_version_id),
        "status": batch.status,
        "total_count": batch.total_count,
        "completed_count": batch.completed_count,
        "success_count": batch.success_count,
        "failed_count": batch.failed_count,
        "stop_requested": batch.stop_requested,
        "current_stock_code": batch.current_stock_code,
        "analysis_cutoff": batch.analysis_cutoff.isoformat(sep=" ") if batch.analysis_cutoff else None,
        "created_at": batch.created_at.isoformat(sep=" "),
        "updated_at": batch.updated_at.isoformat(sep=" "),
    }


def _build_backtest_summary(results: list[dict]) -> dict:
    completed = [r for r in results if r.get("status") == "completed" and r.get("return_pct") is not None]
    returns = [float(r["return_pct"]) for r in completed]
    avg_return = round(sum(returns) / len(returns), 6) if returns else None
    win_rate = round(len([r for r in returns if r > 0]) / len(returns), 6) if returns else None
    max_gain = max(returns) if returns else None
    max_loss = min(returns) if returns else None

    positive = [r for r in returns if r > 0]
    negative = [r for r in returns if r < 0]
    profit_loss_ratio = None
    if positive and negative:
        avg_pos = sum(positive) / len(positive)
        avg_neg_abs = abs(sum(negative) / len(negative))
        profit_loss_ratio = round(avg_pos / avg_neg_abs, 6) if avg_neg_abs > 0 else None

    # 用顺序收益构建净值曲线，用于前端展示回测轨迹
    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    curve = [{"step": 0, "equity": 1.0, "drawdown": 0.0}]
    for idx, ret in enumerate(returns, start=1):
        equity *= (1.0 + ret)
        if equity > peak:
            peak = equity
        drawdown = 0.0 if peak <= 0 else (peak - equity) / peak
        max_drawdown = max(max_drawdown, drawdown)
        curve.append({"step": idx, "equity": round(equity, 6), "drawdown": round(drawdown, 6)})

    return {
        "total": len(results),
        "completed": len(completed),
        "avg_return_pct": avg_return,
        "win_rate": win_rate,
        "max_drawdown_pct": round(max_drawdown, 6) if returns else None,
        "max_gain_pct": round(max_gain, 6) if max_gain is not None else None,
        "max_loss_pct": round(max_loss, 6) if max_loss is not None else None,
        "profit_loss_ratio": profit_loss_ratio,
        "cumulative_return_pct": round(equity - 1.0, 6) if returns else None,
        "equity_curve": curve,
    }


def _parse_report_id_cell(value: str) -> int | None:
    s = (value or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    try:
        f = float(s)
        if abs(f - round(f)) < 1e-9:
            return int(round(f))
    except ValueError:
        return None
    return None


def _resolve_report_ids_from_csv(db: Session, csv_text: str) -> list[int]:
    if not csv_text.strip():
        return []
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    report_ids: list[int] = []
    for raw in reader:
        row = unify_csv_row_for_read(raw)
        rid = _parse_report_id_cell(row.get("report_id", ""))
        if rid is not None:
            report_ids.append(rid)
            continue

        code = row.get("symbol") or row.get("stock_code") or row.get("code") or ""
        if not code:
            continue
        report = db.scalar(
            select(ReportModel)
            .join(ReportModel.stock)
            .options(joinedload(ReportModel.stock), joinedload(ReportModel.prompt_version))
            .where(StockModel.code == code)
            .order_by(ReportModel.generated_at.desc())
            .limit(1)
        )
        if report is not None:
            report_ids.append(report.id)

    # 保序去重
    unique: list[int] = []
    seen = set()
    for rid in report_ids:
        if rid in seen:
            continue
        seen.add(rid)
        unique.append(rid)
    return unique


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request, "app_name": settings.app_name})


@app.get("/api/app-settings")
def app_settings():
    """前端运行时配置（与 .env 一致；不暴露密钥）。"""
    return {
        "max_batch_analyze_stocks": settings.max_batch_analyze_stocks,
    }


@app.get("/api/dashboard")
def dashboard(db: Session = Depends(get_db)):
    return {
        "stats": {
            **stock_service.stats(db),
            **analysis_service.stats(db),
            **backtest_service.stats(db),
            "max_batch_analyze_stocks": settings.max_batch_analyze_stocks,
        },
        "prompt_versions": [
            {
                "id": prompt.id,
                "version": prompt.version,
                "name": prompt.name,
                "template": prompt.template,
                "model_name": prompt.model_name,
                "temperature": prompt.temperature,
                "top_p": prompt.top_p,
                "max_tokens": prompt.max_tokens,
                "status": prompt.status,
                "is_active": prompt.is_active,
                "created_at": prompt.created_at.isoformat(sep=" "),
                "updated_at": prompt.updated_at.isoformat(sep=" "),
            }
            for prompt in prompt_service.list_prompts(db)
        ],
        "stocks": [{"id": s.id, "code": s.code, "name": s.name, "market": s.market, "industry": s.industry} for s in stock_service.list_stocks(db)],
        "stock_lists": [
            {
                "id": item.id,
                "name": item.name,
                "description": item.description,
                "source": item.source,
                "created_at": item.created_at.isoformat(sep=" "),
                "updated_at": item.updated_at.isoformat(sep=" "),
                "stocks": [
                    {"id": link.stock.id, "code": link.stock.code, "name": link.stock.name}
                    for link in item.items
                ],
            }
            for item in stock_service.list_lists(db)
        ],
        "reports": [report_to_dict(item) for item in analysis_service.list_reports(db, limit=50)],
        "batches": [batch_to_dict(item) for item in analysis_service.list_batches(db)],
    }


@app.get("/api/prompts")
def list_prompts(db: Session = Depends(get_db)):
    return [
        {
            "id": prompt.id,
            "version": prompt.version,
            "name": prompt.name,
            "template": prompt.template,
            "model_name": prompt.model_name,
            "temperature": prompt.temperature,
            "top_p": prompt.top_p,
            "max_tokens": prompt.max_tokens,
            "web_search": prompt.web_search,
            "deep_think": prompt.deep_think,
            "status": prompt.status,
            "is_active": prompt.is_active,
            "created_at": prompt.created_at.isoformat(sep=" "),
            "updated_at": prompt.updated_at.isoformat(sep=" "),
        }
        for prompt in prompt_service.list_prompts(db)
    ]


@app.post("/api/prompts")
def create_prompt(payload: PromptVersionCreate, db: Session = Depends(get_db)):
    return prompt_service.create_prompt(db, payload)


@app.put("/api/prompts/{prompt_id}")
def update_prompt(prompt_id: int, payload: PromptVersionCreate, db: Session = Depends(get_db)):
    try:
        return prompt_service.update_prompt(db, prompt_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/prompts/{prompt_id}/activate")
def activate_prompt(prompt_id: int, db: Session = Depends(get_db)):
    try:
        return prompt_service.activate_prompt(db, prompt_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/prompts/{prompt_id}/archive")
def archive_prompt(prompt_id: int, db: Session = Depends(get_db)):
    try:
        return prompt_service.archive_prompt(db, prompt_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.delete("/api/prompts/{prompt_id}")
def delete_prompt(prompt_id: int, db: Session = Depends(get_db)):
    try:
        prompt_service.delete_prompt(db, prompt_id)
    except ValueError as exc:
        message = str(exc)
        status_code = 404 if "不存在" in message else 400
        raise HTTPException(status_code=status_code, detail=message) from exc
    return {"ok": True}


@app.get("/api/stocks")
def list_stocks(search: str | None = None, db: Session = Depends(get_db)):
    return [{"id": s.id, "code": s.code, "name": s.name, "market": s.market, "industry": s.industry} for s in stock_service.list_stocks(db, search)]


@app.post("/api/stocks/import-text")
def import_stocks_text(payload: StockImportText, db: Session = Depends(get_db)):
    try:
        return stock_service.import_from_text(
            db,
            payload.content,
            payload.list_name,
            payload.description,
            list_id=payload.list_id,
            append_to_list=payload.append_to_list,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/stocks/import-file")
async def import_stocks_file(
    file: UploadFile = File(...),
    list_name: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    content = await file.read()
    return stock_service.import_from_file(db, file.filename or "stocks.csv", content, list_name)


@app.get("/api/stock-lists")
def list_stock_lists(db: Session = Depends(get_db)):
    lists = stock_service.list_lists(db)
    return [
        {
            "id": item.id,
            "name": item.name,
            "description": item.description,
            "source": item.source,
            "created_at": item.created_at.isoformat(sep=" "),
            "updated_at": item.updated_at.isoformat(sep=" "),
            "stocks": [
                {"id": relation.stock.id, "code": relation.stock.code, "name": relation.stock.name}
                for relation in item.items
            ],
        }
        for item in lists
    ]


@app.post("/api/stock-lists")
def create_stock_list(payload: StockListCreate, db: Session = Depends(get_db)):
    return stock_service.create_list(db, payload.name, payload.stock_ids, payload.description, payload.source)


@app.get("/api/stock-lists/{stock_list_id}/export")
def export_stock_list(stock_list_id: int, db: Session = Depends(get_db)):
    try:
        return PlainTextResponse(stock_service.export_list_csv(db, stock_list_id), media_type="text/csv")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/stock-lists/filter-from-reports")
def filter_stock_list(payload: FilterListRequest, db: Session = Depends(get_db)):
    report_ids: list[int] | None = None
    if payload.result_filename:
        if not re.match(r'^[\w\-\.]+\.csv$', payload.result_filename):
            raise HTTPException(status_code=400, detail="Invalid filename")
        file_path = Path("data") / "batch_results" / payload.result_filename
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="结果文件不存在")
        report_ids = _resolve_report_ids_from_csv(db, file_path.read_text(encoding="utf-8-sig"))
        if not report_ids:
            raise HTTPException(status_code=400, detail="该结果文件未解析到 report_id 或可映射的 symbol")

    stock_list = stock_service.filter_from_reports(
        db,
        name=payload.name,
        signal=payload.signal,
        min_confidence=payload.min_confidence,
        min_score=payload.min_score,
        prompt_version_id=payload.prompt_version_id,
        report_ids=report_ids,
    )
    db.refresh(stock_list)
    return {
        "id": stock_list.id,
        "name": stock_list.name,
        "stock_count": len(stock_list.items),
        "result_filename": payload.result_filename,
    }


@app.post("/api/analyze/single")
def analyze_single(payload: SingleAnalyzeRequest, db: Session = Depends(get_db)):
    try:
        report = analysis_service.run_single(db, payload.prompt_version_id, payload.stock_id, payload.analysis_cutoff)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    detailed = analysis_service.get_report(db, report.id)
    return report_to_dict(detailed)


@app.post("/api/analyze/batch")
def analyze_batch(payload: BatchAnalyzeRequest, db: Session = Depends(get_db)):
    unique_ids = list(dict.fromkeys(payload.stock_ids or []))
    cap = settings.max_batch_analyze_stocks
    if cap is not None and len(unique_ids) > cap:
        raise HTTPException(
            status_code=400,
            detail=f"批量分析最多允许 {cap} 只股票（AI token 成本控制）",
        )
    try:
        batch, missing_stock_ids = analysis_service.create_batch(db, payload.prompt_version_id, unique_ids, payload.analysis_cutoff)
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("没有可分析的股票"):
            raise HTTPException(status_code=400, detail=msg) from exc
        raise HTTPException(status_code=404, detail=msg) from exc
    out = batch_to_dict(batch)
    if missing_stock_ids:
        out["missing_stock_ids"] = missing_stock_ids
        out["batch_hint"] = (
            "以下 stock_id 在数据库中不存在（不是「未加入某个自选列表」），已跳过、未为其生成分析记录："
            + ", ".join(str(x) for x in missing_stock_ids)
        )
    return out


@app.post("/api/batches/{batch_id}/stop")
def stop_batch(batch_id: int, db: Session = Depends(get_db)):
    try:
        batch = analysis_service.stop_batch(db, batch_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return batch_to_dict(batch)


@app.get("/api/batches")
def list_batches(db: Session = Depends(get_db)):
    return [batch_to_dict(item) for item in analysis_service.list_batches(db)]


@app.get("/api/batches/{batch_id}/reports")
def list_batch_reports(batch_id: int, db: Session = Depends(get_db)):
    batch = db.get(BatchJobModel, batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    stmt = (
        select(ReportModel)
        .join(ReportModel.stock)
        .options(joinedload(ReportModel.stock), joinedload(ReportModel.prompt_version), joinedload(ReportModel.backtests))
        .where(ReportModel.batch_job_id == batch_id)
        .order_by(ReportModel.id.asc())
    )
    reports = list(db.scalars(stmt).unique().all())
    return [report_to_dict(r) for r in reports]


@app.get("/api/batches/{batch_id}/snapshot-csv")
def export_batch_snapshot_csv(batch_id: int, db: Session = Depends(get_db)):
    stmt = (
        select(ReportModel)
        .join(ReportModel.stock)
        .options(joinedload(ReportModel.stock), joinedload(ReportModel.prompt_version))
        .where(ReportModel.batch_job_id == batch_id)
        .order_by(ReportModel.id.asc())
    )
    reports = list(db.scalars(stmt).unique().all())
    if not reports:
        raise HTTPException(status_code=404, detail="该批量任务暂无报告")

    prompt_version = reports[0].prompt_version.version if reports[0].prompt_version else "unknown"
    ts = reports[0].generated_at.strftime("%Y%m%d") if reports[0].generated_at else "unknown"
    filename = f"results_{prompt_version}_{ts}.csv"

    body = render_unified_result_csv([batch_result_csv_row(r) for r in reports])
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return PlainTextResponse(body, media_type="text/csv; charset=utf-8", headers=headers)


@app.get("/api/reports")
def list_reports(
    limit: int = Query(default=200, ge=1, le=500),
    signal: str | None = Query(default=None),
    min_score: float | None = Query(default=None),
    max_score: float | None = Query(default=None),
    prompt_version_id: int | None = Query(default=None),
    stock_search: str | None = Query(default=None),
    status: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    q = (
        select(ReportModel)
        .join(ReportModel.stock)
        .options(
            joinedload(ReportModel.stock),
            joinedload(ReportModel.prompt_version),
            joinedload(ReportModel.backtests),
        )
        .order_by(ReportModel.generated_at.desc())
    )
    conds = []
    if signal:
        conds.append(ReportModel.signal == signal)
    if status:
        conds.append(ReportModel.status == status)
    if prompt_version_id:
        conds.append(ReportModel.prompt_version_id == prompt_version_id)
    if stock_search:
        conds.append(or_(StockModel.code.contains(stock_search), StockModel.name.contains(stock_search)))
    if conds:
        q = q.where(and_(*conds))
    fetch_limit = limit * 4 if (min_score is not None or max_score is not None) else limit
    reports = list(db.scalars(q.limit(fetch_limit)).unique().all())
    if min_score is not None or max_score is not None:
        def _score(r):
            if r.parsed_payload and isinstance(r.parsed_payload, dict):
                return r.parsed_payload.get("composite_score")
            return None
        reports = [
            r for r in reports
            if (s := _score(r)) is not None
            and (min_score is None or s >= min_score)
            and (max_score is None or s <= max_score)
        ]
    return [report_to_dict(item) for item in reports[:limit]]


@app.get("/api/reports/{report_id}")
def get_report(report_id: int, db: Session = Depends(get_db)):
    report = analysis_service.get_report(db, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    return report_to_dict(report)


@app.post("/api/backtests/run")
def run_manual_backtest(payload: ManualBacktestRequest, db: Session = Depends(get_db)):
    if payload.holding_period_type == "fixed" and payload.exit_trade_date is None:
        raise HTTPException(status_code=400, detail="holding_period_type=fixed 时必须提供 exit_trade_date")

    backtest = backtest_service.upsert_backtest(db, payload.report_id, payload.holding_period_type, payload.holding_period_value)
    if payload.buy_trade_date:
        backtest.buy_trade_date = payload.buy_trade_date
    db.commit()
    backtest = backtest_service.run_backtest(
        db,
        backtest,
        benchmark_code=payload.benchmark_code,
        buy_trade_date=payload.buy_trade_date,
        exit_trade_date=payload.exit_trade_date,
    )
    return {
        "id": backtest.id,
        "status": backtest.status,
        "buy_trade_date": backtest.buy_trade_date.isoformat() if backtest.buy_trade_date else None,
        "return_pct": backtest.return_pct,
        "benchmark_return_pct": backtest.benchmark_return_pct,
        "exit_trade_date": backtest.exit_trade_date.isoformat() if backtest.exit_trade_date else None,
    }


@app.get("/api/compare")
def compare_versions(
    prompt_version_ids: str,
    holding_period: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
):
    ids = [int(item) for item in prompt_version_ids.split(",") if item.strip()]
    return backtest_service.compare_versions(db, ids, holding_period)


# ─── Report extra endpoints ─────────────────────────────────────────────────

@app.patch("/api/reports/{report_id}")
def patch_report(report_id: int, payload: dict, db: Session = Depends(get_db)):
    report = db.get(ReportModel, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    if "user_note" in payload:
        report.user_note = payload["user_note"]
    db.commit()
    detailed = analysis_service.get_report(db, report_id)
    return report_to_dict(detailed)


@app.delete("/api/reports/{report_id}")
def delete_report(report_id: int, db: Session = Depends(get_db)):
    report = db.get(ReportModel, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    db.delete(report)
    db.commit()
    return {"ok": True}


# ─── Stock CRUD ─────────────────────────────────────────────────────────────

@app.patch("/api/stocks/{stock_id}")
def update_stock(stock_id: int, payload: dict, db: Session = Depends(get_db)):
    stock = db.get(StockModel, stock_id)
    if not stock:
        raise HTTPException(status_code=404, detail="股票不存在")
    for field in ("name", "code", "market", "industry"):
        if field in payload:
            setattr(stock, field, payload[field])
    db.commit()
    return {"id": stock.id, "code": stock.code, "name": stock.name, "market": stock.market, "industry": stock.industry}


@app.delete("/api/stocks/{stock_id}")
def delete_stock(stock_id: int, db: Session = Depends(get_db)):
    stock = db.get(StockModel, stock_id)
    if not stock:
        raise HTTPException(status_code=404, detail="股票不存在")
    report_stmt = select(ReportModel).where(ReportModel.stock_id == stock_id)
    for report in db.scalars(report_stmt).all():
        db.delete(report)
    item_stmt = select(StockListItem).where(StockListItem.stock_id == stock_id)
    for item in db.scalars(item_stmt).all():
        db.delete(item)
    db.delete(stock)
    db.commit()
    return {"ok": True}


# ─── Stock-list CRUD ─────────────────────────────────────────────────────────

@app.delete("/api/stock-lists/{list_id}")
def delete_stock_list(list_id: int, db: Session = Depends(get_db)):
    sl = db.get(StockListModel, list_id)
    if not sl:
        raise HTTPException(status_code=404, detail="列表不存在")
    db.delete(sl)
    db.commit()
    return {"ok": True}


@app.post("/api/stock-lists/{list_id}/stocks")
def add_stocks_to_list(list_id: int, payload: dict, db: Session = Depends(get_db)):
    try:
        added = stock_service.add_stocks_to_list(db, list_id, payload.get("stock_ids", []))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    db.commit()
    return {"added": added}


@app.delete("/api/stock-lists/{list_id}/stocks/{stock_id}")
def remove_stock_from_list(list_id: int, stock_id: int, db: Session = Depends(get_db)):
    item = db.scalar(
        select(StockListItem).where(
            StockListItem.stock_list_id == list_id,
            StockListItem.stock_id == stock_id,
        )
    )
    if not item:
        raise HTTPException(status_code=404, detail="不在该列表中")
    db.delete(item)
    db.commit()
    return {"ok": True}


@app.post("/api/stock-lists/{list_id}/dedup")
def dedup_stock_list(list_id: int, db: Session = Depends(get_db)):
    sl = db.get(StockListModel, list_id)
    if not sl:
        raise HTTPException(status_code=404, detail="列表不存在")
    seen_codes: set[str] = set()
    removed = 0
    for item in list(sl.items):
        code = item.stock.code if item.stock else ""
        if code in seen_codes:
            db.delete(item)
            removed += 1
        else:
            seen_codes.add(code)
    db.commit()
    return {"removed": removed}


# ─── Batch backtest ─────────────────────────────────────────────────────────

@app.post("/api/backtests/run-batch")
def run_batch_backtests(payload: dict, db: Session = Depends(get_db)):
    """
    payload = {
        "report_ids": [1, 2, 3],
        "holding_period_type": "trading",
        "holding_period_value": 30
    }
    """
    report_ids: list[int] = payload.get("report_ids", [])
    htype: str = payload.get("holding_period_type", "trading")
    hvalue: int = int(payload.get("holding_period_value", 30))
    weight_mode: str = payload.get("weight_mode", "equal")
    initial_capital: float = float(payload.get("initial_capital", 100000))
    benchmark_code: str | None = payload.get("benchmark_code")
    buy_trade_date_raw: str | None = payload.get("buy_trade_date")
    exit_trade_date_raw: str | None = payload.get("exit_trade_date")
    buy_trade_date = None
    exit_trade_date = None
    if buy_trade_date_raw:
        try:
            buy_trade_date = datetime.fromisoformat(buy_trade_date_raw).date()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="buy_trade_date 必须是 YYYY-MM-DD") from exc
    if exit_trade_date_raw:
        try:
            exit_trade_date = datetime.fromisoformat(exit_trade_date_raw).date()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="exit_trade_date 必须是 YYYY-MM-DD") from exc

    if htype not in {"trading", "workday", "fixed", "calendar"}:
        raise HTTPException(
            status_code=400,
            detail="holding_period_type 仅支持 trading / workday / calendar / fixed",
        )
    if htype == "fixed" and exit_trade_date is None:
        raise HTTPException(status_code=400, detail="holding_period_type=fixed 时必须提供 exit_trade_date")
    if htype == "fixed":
        hvalue = 1

    if weight_mode not in {"equal", "score"}:
        raise HTTPException(status_code=400, detail="weight_mode 仅支持 equal 或 score")

    try:
        return backtest_service.run_portfolio_backtest(
            db,
            report_ids=report_ids,
            holding_period_type=htype,
            holding_period_value=hvalue,
            buy_trade_date=buy_trade_date,
            exit_trade_date=exit_trade_date,
            benchmark_code=benchmark_code,
            weight_mode=weight_mode,
            initial_capital=initial_capital,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/backtests/run-csv")
def run_csv_backtests(payload: dict, db: Session = Depends(get_db)):
    csv_text: str = payload.get("csv_text", "")
    htype: str = payload.get("holding_period_type", "trading")
    hvalue: int = int(payload.get("holding_period_value", 30))
    buy_trade_date: str | None = payload.get("buy_trade_date")
    exit_trade_date: str | None = payload.get("exit_trade_date")
    weight_mode: str = payload.get("weight_mode", "equal")
    initial_capital: float = float(payload.get("initial_capital", 100000))
    benchmark_code: str | None = payload.get("benchmark_code")
    report_ids = _resolve_report_ids_from_csv(db, csv_text)
    if not report_ids:
        raise HTTPException(status_code=400, detail="CSV 中未解析到可回测的 report_id 或 symbol")
    result = run_batch_backtests(
        {
            "report_ids": report_ids,
            "holding_period_type": htype,
            "holding_period_value": hvalue,
            "buy_trade_date": buy_trade_date,
            "exit_trade_date": exit_trade_date,
            "weight_mode": weight_mode,
            "initial_capital": initial_capital,
            "benchmark_code": benchmark_code,
        },
        db,
    )
    result["resolved_report_ids"] = report_ids
    return result


# ─── Batch result file browser ──────────────────────────────────────────────

@app.get("/api/files/batch-results")
def list_batch_result_files():
    """List available CSV files in data/batch_results/ for the file browser."""
    out_dir = Path("data") / "batch_results"
    if not out_dir.exists():
        return []
    files = sorted(out_dir.glob("results_*.csv"), key=lambda f: f.stat().st_mtime, reverse=True)
    return [
        {
            "filename": f.name,
            "size_kb": round(f.stat().st_size / 1024, 1),
            "modified": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        }
        for f in files[:100]
    ]


@app.get("/api/files/batch-results/{filename}")
def get_batch_result_file_content(filename: str):
    """Return CSV content of a specific batch result file."""
    if not re.match(r'^[\w\-\.]+\.csv$', filename):
        raise HTTPException(status_code=400, detail="Invalid filename")
    file_path = Path("data") / "batch_results" / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return Response(
        content=file_path.read_text(encoding="utf-8-sig"),
        media_type="text/plain; charset=utf-8",
    )


# ─── Reports export (CSV) ───────────────────────────────────────────────────

@app.post("/api/reports/export-csv")
def export_reports_csv(payload: dict, db: Session = Depends(get_db)):
    """导出与批量结果一致的清单 CSV（不含 raw_report 正文；正文仍在库与本地 txt）。"""
    report_ids: list[int] = payload.get("report_ids", [])
    if not report_ids:
        raise HTTPException(status_code=400, detail="report_ids 不能为空")
    reports = [analysis_service.get_report(db, rid) for rid in report_ids]
    reports = [r for r in reports if r is not None]
    if not reports:
        raise HTTPException(status_code=400, detail="未找到有效报告")
    body = render_unified_result_csv([batch_result_csv_row(r) for r in reports])
    return PlainTextResponse(body, media_type="text/csv; charset=utf-8")
