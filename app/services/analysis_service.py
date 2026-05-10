from __future__ import annotations

import json
import csv
import logging
import os
import random
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.database import SessionLocal
from app.models import BatchJob, PromptVersion, Report, Stock
from app.services.ai_provider import AIProvider
from app.services.backtest_service import BacktestService
from app.services.report_export import (
    BATCH_RESULT_CSV_FIELDNAMES,
    batch_result_csv_row,
    write_analysis_result_txt,
    write_market_io_files,
)
from app.services.stock_think_info_fetcher import StockThinkInfoFetcher
from app.utils import build_market_context_dict, parse_signal_payload, utcnow

logger = logging.getLogger(__name__)


@dataclass
class _ReportAiBundle:
    """单条报告：AkShare/Info 阶段完成后，供 DeepSeek 与落库复用的数据包。"""

    report_id: int
    code: str
    name: str
    market_context: dict
    prompt_text: str
    info_raw_text: str
    info_processed_text: str
    market_io_paths: dict
    model_name: str
    temperature: float
    top_p: float
    max_tokens: int
    web_search: bool
    deep_think: bool


def _format_market_context_as_text(ctx: dict) -> str:
    """将 ``build_market_context_dict`` 返回的行情 dict 格式化为人类可读文本（备用）。"""
    lines: list[str] = []
    lines.append(f"# 股票信息")
    lines.append(f"代码: {ctx.get('stock_code', '')}")
    lines.append(f"名称: {ctx.get('stock_name', '')}")
    lines.append(f"截止日期: {ctx.get('cutoff', '')}")
    lines.append("")

    basic = ctx.get("basic_info") or {}
    if basic:
        lines.append("# 基本信息")
        for k, v in basic.items():
            lines.append(f"  {k}: {v}")
        lines.append("")

    tech = ctx.get("technical") or {}
    if tech:
        lines.append("# 技术指标")
        for k, v in tech.items():
            lines.append(f"  {k}: {v}")
        lines.append("")

    recent = ctx.get("recent_prices") or []
    if recent:
        lines.append("# 近期价格（最近10个交易日）")
        for row in recent:
            lines.append(f"  {row}")
        lines.append("")

    return "\n".join(lines)


class AnalysisService:
    def __init__(self, ai_provider: AIProvider, backtest_service: BacktestService) -> None:
        self.ai_provider = ai_provider
        self.backtest_service = backtest_service
        self.settings = get_settings()
        self._executor = ThreadPoolExecutor(max_workers=self.settings.max_concurrent_batch_workers)
        self._ai_executor = ThreadPoolExecutor(max_workers=self.settings.max_concurrent_analysis)
        self._active_batches: set[int] = set()
        self._lock = threading.Lock()
        # 同一批量内多报告并行时，避免 SQLite 上 completed_count 等读改写丢失更新
        self._batch_progress_locks: dict[int, threading.Lock] = {}
        self._batch_progress_locks_guard = threading.Lock()
        self._stop_event = threading.Event()
        self._maintenance_thread: threading.Thread | None = None

    def start(self) -> None:
        if self._maintenance_thread and self._maintenance_thread.is_alive():
            return
        self._maintenance_thread = threading.Thread(target=self._maintenance_loop, daemon=True)
        self._maintenance_thread.start()
        self.resume_incomplete_batches()

    def stop(self) -> None:
        self._stop_event.set()
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._ai_executor.shutdown(wait=False, cancel_futures=True)

    def run_single(self, db: Session, prompt_version_id: int, stock_id: int, analysis_cutoff: datetime | None) -> Report:
        prompt = db.get(PromptVersion, prompt_version_id)
        stock = db.get(Stock, stock_id)
        if prompt is None or stock is None:
            raise ValueError("提示词或股票不存在")
        report = self._create_report(db, stock, prompt, analysis_cutoff, batch_job=None)
        db.commit()
        self._execute_report(report.id)
        db.refresh(report)
        return report

    def create_batch(self, db: Session, prompt_version_id: int, stock_ids: list[int], analysis_cutoff: datetime | None) -> tuple[BatchJob, list[int]]:
        """返回 (批量任务, 在 stocks 表中不存在的 stock_id 列表，顺序与请求中去重后一致)。"""
        prompt = db.get(PromptVersion, prompt_version_id)
        if prompt is None:
            raise ValueError("提示词版本不存在")
        batch = BatchJob(
            prompt_version_id=prompt_version_id,
            status="pending",
            total_count=0,
            analysis_cutoff=analysis_cutoff,
        )
        db.add(batch)
        db.flush()
        stocks = list(db.scalars(select(Stock).where(Stock.id.in_(stock_ids))).all())
        by_id = {s.id: s for s in stocks}
        ordered = [by_id[sid] for sid in stock_ids if sid in by_id]
        missing = [sid for sid in dict.fromkeys(stock_ids) if sid not in by_id]
        if not ordered:
            db.delete(batch)
            db.commit()
            raise ValueError("没有可分析的股票：提交的 stock_id 在系统中均不存在")
        batch.total_count = len(ordered)
        for stock in ordered:
            self._create_report(db, stock, prompt, analysis_cutoff, batch_job=batch)
        db.commit()
        self.resume_batch(batch.id)
        db.refresh(batch)
        return batch, missing

    def stop_batch(self, db: Session, batch_id: int) -> BatchJob:
        batch = db.get(BatchJob, batch_id)
        if batch is None:
            raise ValueError("批量任务不存在")
        batch.stop_requested = True
        if batch.status in ("pending", "running"):
            batch.status = "stopping"
        db.commit()
        db.refresh(batch)
        return batch

    def _batch_stop_requested(self, db: Session, report_id: int) -> bool:
        report = db.get(Report, report_id)
        if report is None or report.batch_job_id is None:
            return False
        batch = db.get(BatchJob, report.batch_job_id)
        return bool(batch and batch.stop_requested)

    def _cancel_running_report_for_stop(
        self,
        db: Session,
        report_id: int,
        message: str,
        *,
        batch_progress_lock: threading.Lock | None = None,
    ) -> None:
        """单条报告在 AkShare/AI 间隙收到终止：标为 cancelled，completed_count+1。"""
        report = db.get(Report, report_id)
        if report is None or report.status not in ("pending", "running"):
            return
        report.status = "cancelled"
        report.error_message = message
        report.generated_at = utcnow()
        if report.batch_job_id:

            def _bump() -> None:
                batch = db.get(BatchJob, report.batch_job_id)
                if batch:
                    batch.completed_count += 1
                    batch.updated_at = utcnow()

            if batch_progress_lock is not None:
                with batch_progress_lock:
                    _bump()
            else:
                _bump()
        db.commit()

    def _finalize_batch_stop(self, db: Session, batch_id: int) -> None:
        """循环顶部发现 stop：取消所有仍 pending 的报告，任务标 stopped，导出 CSV/TXT。"""
        batch = db.get(BatchJob, batch_id)
        if batch is None:
            return
        for rep in db.scalars(
            select(Report).where(Report.batch_job_id == batch_id, Report.status == "pending")
        ).all():
            rep.status = "cancelled"
            rep.error_message = "批量任务已终止（未开始）"
            rep.generated_at = utcnow()
            batch.completed_count += 1
        batch.status = "stopped"
        batch.current_stock_code = None
        batch.updated_at = utcnow()
        db.commit()
        self._save_batch_snapshot(batch_id)

    def list_batches(self, db: Session) -> list[BatchJob]:
        stmt = select(BatchJob).options(joinedload(BatchJob.prompt_version)).order_by(BatchJob.created_at.desc())
        return list(db.scalars(stmt).all())

    def list_reports(self, db: Session, limit: int = 100) -> list[Report]:
        stmt = (
            select(Report)
            .options(joinedload(Report.stock), joinedload(Report.prompt_version), joinedload(Report.backtests))
            .order_by(Report.generated_at.desc())
            .limit(limit)
        )
        return list(db.scalars(stmt).unique().all())

    def get_report(self, db: Session, report_id: int) -> Report | None:
        stmt = (
            select(Report)
            .options(joinedload(Report.stock), joinedload(Report.prompt_version), joinedload(Report.backtests))
            .where(Report.id == report_id)
        )
        return db.scalar(stmt)

    def stats(self, db: Session) -> dict:
        return {
            "report_count": db.scalar(select(func.count()).select_from(Report)) or 0,
            "report_completed": db.scalar(select(func.count()).select_from(Report).where(Report.status == "completed")) or 0,
            "batch_running": db.scalar(
                select(func.count()).select_from(BatchJob).where(BatchJob.status.in_(["pending", "running", "stopping"]))
            )
            or 0,
        }

    def resume_incomplete_batches(self) -> None:
        with SessionLocal() as db:
            batches = list(db.scalars(select(BatchJob).where(BatchJob.status.in_(["pending", "running", "stopping"]))).all())
            for batch in batches:
                self.resume_batch(batch.id)

    def resume_batch(self, batch_id: int) -> None:
        with self._lock:
            if batch_id in self._active_batches:
                return
            self._active_batches.add(batch_id)
        self._executor.submit(self._run_batch, batch_id)

    def _maintenance_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                with SessionLocal() as db:
                    self.backtest_service.process_pending(db)
            except Exception:
                logger.exception("定时回测 process_pending 失败")
            time.sleep(10)

    def _batch_progress_lock(self, batch_id: int) -> threading.Lock:
        with self._batch_progress_locks_guard:
            lk = self._batch_progress_locks.get(batch_id)
            if lk is None:
                lk = threading.Lock()
                self._batch_progress_locks[batch_id] = lk
            return lk

    def _run_batch(self, batch_id: int) -> None:
        """批量：在 `_executor` 工作线程中循环；每条报告 **串行** `_prepare_report_bundle`
        （AkShare 经 `_no_proxy` 全进程串行 + 约 0.8～1.2s/次）；bundle 就绪后提交到 **全进程共享** 的
        `_ai_executor`（容量由 ``MAX_CONCURRENT_ANALYSIS`` 限定，与单条分析共用）。

        同时处于数据准备阶段的批量个数由 ``MAX_CONCURRENT_BATCH_WORKERS`` 限定（`_executor`）。
        """
        progress_lock = self._batch_progress_lock(batch_id)
        max_ai = max(1, self.settings.max_concurrent_analysis)
        inflight: dict[Future, int] = {}

        def _drain_futures(*, block: bool) -> None:
            if not inflight:
                return
            timeout = None if block else 0.0
            done, _ = wait(list(inflight.keys()), timeout=timeout, return_when=FIRST_COMPLETED)
            for f in done:
                inflight.pop(f, None)
                f.result()

        try:
            with SessionLocal() as db:
                batch = db.get(BatchJob, batch_id)
                if batch is None:
                    return
                batch.status = "running"
                db.commit()

            stopped = False
            while True:
                _drain_futures(block=False)
                while len(inflight) >= max_ai:
                    _drain_futures(block=True)

                with SessionLocal() as db:
                    batch = db.get(BatchJob, batch_id)
                    if batch is None:
                        return
                    if batch.stop_requested:
                        self._finalize_batch_stop(db, batch_id)
                        db.commit()
                        stopped = True
                        break
                    rid = db.scalar(
                        select(Report.id)
                        .where(Report.batch_job_id == batch_id, Report.status == "pending")
                        .order_by(Report.id.asc())
                        .limit(1)
                    )
                    if rid is None:
                        if not inflight:
                            batch.status = "completed"
                            batch.current_stock_code = None
                            batch.updated_at = utcnow()
                            db.commit()
                            self._save_batch_snapshot(batch_id)
                            return
                        db.commit()
                        break
                    rep = db.get(Report, rid)
                    batch.current_stock_code = rep.stock.code if rep and rep.stock else None
                    db.commit()

                try:
                    bundle = self._prepare_report_bundle(rid, progress_lock)
                except Exception as exc:
                    logger.warning("报告 %s 数据准备失败: %s", rid, exc, exc_info=True)
                    self._persist_report_failure(rid, exc, progress_lock)
                    continue

                if bundle is None:
                    continue

                with SessionLocal() as db:
                    if self._batch_stop_requested(db, rid):
                        self._cancel_running_report_for_stop(
                            db,
                            rid,
                            "批量任务已终止（数据就绪，未送 AI）",
                            batch_progress_lock=progress_lock,
                        )
                        continue

                fut = self._ai_executor.submit(self._ai_worker_for_batch, rid, bundle, progress_lock)
                inflight[fut] = rid

            while inflight:
                _drain_futures(block=True)

            if stopped:
                return

            with SessionLocal() as db:
                batch = db.get(BatchJob, batch_id)
                if batch and batch.status not in ("stopped", "failed"):
                    batch.status = "completed"
                    batch.current_stock_code = None
                    batch.updated_at = utcnow()
                    db.commit()
            self._save_batch_snapshot(batch_id)
        finally:
            with self._batch_progress_locks_guard:
                self._batch_progress_locks.pop(batch_id, None)
            with self._lock:
                self._active_batches.discard(batch_id)

    def _create_report(
        self,
        db: Session,
        stock: Stock,
        prompt: PromptVersion,
        analysis_cutoff: datetime | None,
        batch_job: BatchJob | None,
    ) -> Report:
        cutoff = analysis_cutoff or utcnow()
        report = Report(
            stock_id=stock.id,
            prompt_version_id=prompt.id,
            batch_job_id=batch_job.id if batch_job else None,
            status="pending",
            generated_at=utcnow(),
            market_data_cutoff=cutoff,
        )
        db.add(report)
        return report

    def _save_batch_snapshot(self, batch_id: int) -> None:
        """批量任务完成后自动导出结果 CSV，便于按日期回测。"""
        with SessionLocal() as db:
            reports = list(
                db.scalars(
                    select(Report)
                    .options(joinedload(Report.stock), joinedload(Report.prompt_version))
                    .where(Report.batch_job_id == batch_id)
                    .order_by(Report.id.asc())
                ).all()
            )
            if not reports:
                return

            prompt_version = reports[0].prompt_version.version if reports[0].prompt_version else "unknown"
            ts = reports[0].generated_at.strftime("%Y%m%d_%H%M%S")
            out_dir = Path("data") / "batch_results"
            out_dir.mkdir(parents=True, exist_ok=True)
            base_name = f"results_{prompt_version}_{ts}_batch{batch_id}"
            out_file = out_dir / f"{base_name}.csv"

            with out_file.open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=BATCH_RESULT_CSV_FIELDNAMES)
                writer.writeheader()
                for report in reports:
                    writer.writerow(batch_result_csv_row(report))

    def _abort_prepare_due_to_market_data(
        self,
        report_id: int,
        message: str,
        batch_progress_lock: threading.Lock | None,
    ) -> None:
        """AkShare/行情不可用：将报告标为 failed，不进入 InfoFetcher 与 AI。"""
        logger.error("报告 %s 行情阶段中止: %s", report_id, message)
        self._persist_report_failure(report_id, RuntimeError(message), batch_progress_lock)

    def _prepare_report_bundle(
        self, report_id: int, batch_progress_lock: threading.Lock | None = None
    ) -> _ReportAiBundle | None:
        """数据准备（无 DeepSeek）：仅经 ``StockThinkInfoFetcher`` 拉数并生成文本；再由其返回的日线
        调用 ``build_market_context_dict`` 生成附录 JSON。回测仍用 ``BacktestService`` 内的 ``MarketDataService``。

        合并后仍写入 ORM 字段 ``market_snapshot``（历史兼容）。若批量终止、报告缺失、或拉数失败则返回 None
        （失败时已标 failed，不会调用 AI）。"""
        with SessionLocal() as db:
            report = db.scalar(
                select(Report)
                .options(joinedload(Report.stock), joinedload(Report.prompt_version), joinedload(Report.batch_job))
                .where(Report.id == report_id)
            )
            if report is None:
                return None
            if self._batch_stop_requested(db, report_id):
                self._cancel_running_report_for_stop(
                    db, report_id, "批量任务已终止", batch_progress_lock=batch_progress_lock
                )
                return None
            report.status = "running"
            db.commit()

        with SessionLocal() as db:
            if self._batch_stop_requested(db, report_id):
                self._cancel_running_report_for_stop(
                    db, report_id, "批量任务已终止", batch_progress_lock=batch_progress_lock
                )
                return None
            report = db.scalar(
                select(Report)
                .options(joinedload(Report.stock), joinedload(Report.prompt_version), joinedload(Report.batch_job))
                .where(Report.id == report_id)
            )
            if report is None:
                return None
            code, name, cutoff = report.stock.code, report.stock.name or "", report.market_data_cutoff

        gap_lo = float(os.getenv("ANALYSIS_SNAPSHOT_TO_INFO_GAP_MIN", "0.35"))
        gap_hi = float(os.getenv("ANALYSIS_SNAPSHOT_TO_INFO_GAP_MAX", "1.15"))
        if gap_hi < gap_lo:
            gap_lo, gap_hi = gap_hi, gap_lo
        time.sleep(random.uniform(gap_lo, gap_hi))

        with SessionLocal() as db:
            if self._batch_stop_requested(db, report_id):
                self._cancel_running_report_for_stop(
                    db, report_id, "批量任务已终止（进入行情拉取前）", batch_progress_lock=batch_progress_lock
                )
                return None

        try:
            info_processed_text, info_raw_text, sidecar = StockThinkInfoFetcher().collect_raw_and_processed_text(
                code,
                name,
                cutoff,
            )
        except Exception as exc:
            self._abort_prepare_due_to_market_data(
                report_id,
                f"AkShare/InfoFetcher 拉取数据失败，已中止分析（未调用 AI）。原因: {exc}",
                batch_progress_lock,
            )
            return None

        daily_df = sidecar.get("daily")
        if daily_df is None or getattr(daily_df, "empty", True):
            self._abort_prepare_due_to_market_data(
                report_id,
                "InfoFetcher 返回的日线为空，已中止分析（未调用 AI）。",
                batch_progress_lock,
            )
            return None

        basic_info = sidecar.get("basic_info") if isinstance(sidecar.get("basic_info"), dict) else {}
        market_ctx = build_market_context_dict(
            code,
            name,
            cutoff,
            daily=daily_df,
            basic_info=basic_info,
        )

        with SessionLocal() as db:
            if self._batch_stop_requested(db, report_id):
                self._cancel_running_report_for_stop(
                    db, report_id, "批量任务已终止（行情文本后）", batch_progress_lock=batch_progress_lock
                )
                return None

        market_io_paths = write_market_io_files(report_id, code, name, info_raw_text, info_processed_text)

        with SessionLocal() as db:
            if self._batch_stop_requested(db, report_id):
                self._cancel_running_report_for_stop(
                    db, report_id, "批量任务已终止（落盘后）", batch_progress_lock=batch_progress_lock
                )
                return None
            report = db.scalar(
                select(Report)
                .options(joinedload(Report.stock), joinedload(Report.prompt_version), joinedload(Report.batch_job))
                .where(Report.id == report_id)
            )
            if report is None:
                return None
            pv = report.prompt_version
            model_name = pv.model_name
            temperature = pv.temperature
            top_p = pv.top_p
            max_tokens = pv.max_tokens
            web_search = pv.web_search
            deep_think = pv.deep_think
            template = pv.template

        class _PermissiveDict(dict):
            def __missing__(self, key: str) -> str:
                return ""

        data_text = info_processed_text
        symbol_str = f"{code} {name}"
        prompt_text = template.format_map(
            _PermissiveDict(
                stock_code=code,
                stock_name=name,
                latest_data=data_text,
                symbol=symbol_str,
                data_text=data_text,
            )
        )

        return _ReportAiBundle(
            report_id=report_id,
            code=code,
            name=name,
            market_context=market_ctx,
            prompt_text=prompt_text,
            info_raw_text=info_raw_text,
            info_processed_text=info_processed_text,
            market_io_paths=market_io_paths,
            model_name=model_name,
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            web_search=web_search,
            deep_think=deep_think,
        )

    def _ai_worker_for_batch(
        self,
        report_id: int,
        bundle: _ReportAiBundle,
        batch_progress_lock: threading.Lock | None,
    ) -> None:
        """批量专用：仅 DeepSeek + 落库（与数据准备线程分离）。"""
        try:
            with SessionLocal() as db:
                if self._batch_stop_requested(db, report_id):
                    self._cancel_running_report_for_stop(
                        db, report_id, "批量任务已终止（送 AI 前）", batch_progress_lock=batch_progress_lock
                    )
                    return
            raw_report = self.ai_provider.generate_report(
                bundle.prompt_text,
                bundle.market_context,
                model_name=bundle.model_name,
                temperature=bundle.temperature,
                top_p=bundle.top_p,
                max_tokens=bundle.max_tokens,
                web_search=bundle.web_search,
                deep_think=bundle.deep_think,
            )
            self._persist_report_success(report_id, bundle, raw_report, batch_progress_lock)
        except Exception as exc:
            logger.exception("报告 %s DeepSeek 或落库失败", report_id)
            self._persist_report_failure(report_id, exc, batch_progress_lock)

    def _persist_report_success(
        self,
        report_id: int,
        bundle: _ReportAiBundle,
        raw_report: str,
        batch_progress_lock: threading.Lock | None,
    ) -> None:
        signal, confidence, payload = parse_signal_payload(raw_report)
        safe_payload = json.loads(json.dumps(payload or {}, ensure_ascii=False, default=str))
        analysis_report_file = write_analysis_result_txt(
            report_id,
            bundle.code,
            bundle.name,
            safe_payload.get("composite_score") if isinstance(safe_payload, dict) else None,
            raw_report or "",
        )
        merged = dict(bundle.market_context or {})
        merged["info_fetcher_processed_text"] = bundle.info_processed_text
        merged["info_fetcher_raw_text"] = bundle.info_raw_text
        merged["market_io_paths"] = bundle.market_io_paths
        merged["analysis_report_file"] = analysis_report_file
        safe_merged = json.loads(json.dumps(merged, ensure_ascii=False, default=str))

        with SessionLocal() as db:
            report = db.scalar(
                select(Report)
                .options(joinedload(Report.stock), joinedload(Report.prompt_version), joinedload(Report.batch_job))
                .where(Report.id == report_id)
            )
            if report is None:
                return
            report.raw_report = raw_report
            report.signal = signal or "持有"
            report.confidence = confidence
            report.parsed_payload = safe_payload
            report.market_snapshot = safe_merged
            report.generated_at = utcnow()
            report.status = "completed"
            report.error_message = None
            self.backtest_service.ensure_default_backtests(db, report)
            if report.batch_job_id:

                def _bump_ok() -> None:
                    batch = db.get(BatchJob, report.batch_job_id)
                    if batch:
                        batch.completed_count += 1
                        batch.success_count += 1
                        if batch.completed_count >= batch.total_count and not batch.stop_requested:
                            batch.status = "completed"
                            batch.current_stock_code = None
                        batch.updated_at = utcnow()

                if batch_progress_lock is not None:
                    with batch_progress_lock:
                        _bump_ok()
                else:
                    _bump_ok()
            db.commit()

    def _persist_report_failure(
        self,
        report_id: int,
        exc: BaseException,
        batch_progress_lock: threading.Lock | None,
    ) -> None:
        with SessionLocal() as db:
            report = db.get(Report, report_id)
            if report is None:
                return
            if report.status in ("completed", "cancelled"):
                return
            report.status = "failed"
            report.error_message = str(exc)
            if report.batch_job_id:

                def _bump_fail() -> None:
                    batch = db.get(BatchJob, report.batch_job_id)
                    if batch:
                        batch.completed_count += 1
                        batch.failed_count += 1
                        if batch.completed_count >= batch.total_count and not batch.stop_requested:
                            batch.status = "completed"
                            batch.current_stock_code = None
                        batch.updated_at = utcnow()

                if batch_progress_lock is not None:
                    with batch_progress_lock:
                        _bump_fail()
                else:
                    _bump_fail()
            db.commit()

    def _execute_report(self, report_id: int, *, batch_progress_lock: threading.Lock | None = None) -> None:
        """单条分析：数据准备（本线程）→ 与批量共用 `_ai_executor` 执行 DeepSeek 与落库。"""
        try:
            bundle = self._prepare_report_bundle(report_id, batch_progress_lock)
            if bundle is None:
                return
            with SessionLocal() as db:
                if self._batch_stop_requested(db, report_id):
                    self._cancel_running_report_for_stop(
                        db, report_id, "批量任务已终止（送 AI 前）", batch_progress_lock=batch_progress_lock
                    )
                    return
            fut = self._ai_executor.submit(self._ai_worker_for_batch, report_id, bundle, batch_progress_lock)
            fut.result()
        except Exception as exc:
            logger.exception("报告 %s 执行失败", report_id)
            self._persist_report_failure(report_id, exc, batch_progress_lock)
