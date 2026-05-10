from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models import BacktestResult, Report
from app.services.market_service import MarketDataService
from app.utils import utcnow


class BacktestService:
    DEFAULT_TRADING_PERIODS = (30, 40, 50)

    def __init__(self, market_service: MarketDataService) -> None:
        self.market_service = market_service

    def ensure_default_backtests(self, db: Session, report: Report) -> None:
        for period in self.DEFAULT_TRADING_PERIODS:
            self.upsert_backtest(db, report.id, "trading", period)
        db.commit()

    def upsert_backtest(self, db: Session, report_id: int, period_type: str, period_value: int) -> BacktestResult:
        result = db.scalar(
            select(BacktestResult).where(
                BacktestResult.report_id == report_id,
                BacktestResult.holding_period_type == period_type,
                BacktestResult.holding_period_value == period_value,
            )
        )
        if result is None:
            result = BacktestResult(
                report_id=report_id,
                holding_period_type=period_type,
                holding_period_value=period_value,
                status="pending",
            )
            db.add(result)
        return result

    def run_backtest(
        self,
        db: Session,
        backtest: BacktestResult,
        benchmark_code: str = None,
        buy_trade_date: date | None = None,
        exit_trade_date: date | None = None,
    ) -> BacktestResult:
        report = db.scalar(select(Report).options(joinedload(Report.stock)).where(Report.id == backtest.report_id))
        if report is None:
            raise ValueError("报告不存在")

        if report.stock is None:
            raise ValueError("报告的股票信息未加载")

        effective_buy_date = buy_trade_date or backtest.buy_trade_date or report.market_data_cutoff.date()
        backtest.buy_trade_date = effective_buy_date

        history = None
        try:
            history = self.market_service.fetch_history(
                report.stock.code,
                effective_buy_date - timedelta(days=30),
                utcnow().date() + timedelta(days=5),
            )
        except Exception as e:
            backtest.status = "failed"
            backtest.error_message = f"行情数据加载失败: {e}"
            db.commit()
            return backtest

        if history is None or history.empty or "日期" not in history:
            backtest.status = "failed"
            backtest.error_message = "未获取到行情数据"
            db.commit()
            return backtest

        buy_row = history[history["日期"].dt.date >= effective_buy_date].head(1)
        if buy_row.empty:
            backtest.status = "pending"
            backtest.error_message = f"买入日 {effective_buy_date.isoformat()} 尚未到来"
            db.commit()
            return backtest

        buy_idx = buy_row.index[0]
        buy_bar = history.loc[buy_idx]
        report.buy_trade_date = buy_bar["日期"].date()
        report.buy_price = float(buy_bar["开盘"])
        backtest.buy_trade_date = report.buy_trade_date

        exit_bar = self._resolve_exit_bar(
            history,
            buy_idx,
            backtest.holding_period_type,
            backtest.holding_period_value,
            exit_trade_date=exit_trade_date,
        )
        if exit_bar is None:
            backtest.status = "pending"
            backtest.error_message = "未来行情不足，等待更多数据"
            db.commit()
            return backtest

        exit_date, exit_price = exit_bar
        backtest.exit_trade_date = exit_date
        backtest.exit_price = round(exit_price, 4)
        backtest.return_pct = round((exit_price / report.buy_price - 1) * 100, 2)

        benchmark_history = None
        if benchmark_code:
            try:
                benchmark_history = self.market_service.fetch_benchmark_history(
                    benchmark_code,
                    effective_buy_date - timedelta(days=30),
                    utcnow().date() + timedelta(days=5),
                )
            except Exception:
                benchmark_history = None

        if benchmark_history is not None and not benchmark_history.empty:
            benchmark_buy_row = benchmark_history[benchmark_history["日期"].dt.date >= report.buy_trade_date].head(1)
            if not benchmark_buy_row.empty:
                benchmark_buy_idx = benchmark_buy_row.index[0]
                benchmark_exit_bar = self._resolve_exit_bar(
                    benchmark_history,
                    benchmark_buy_idx,
                    backtest.holding_period_type,
                    backtest.holding_period_value,
                    exit_trade_date=exit_trade_date,
                )
                if benchmark_exit_bar:
                    _, benchmark_exit_price = benchmark_exit_bar
                    benchmark_buy_price = float(benchmark_buy_row.iloc[0]["开盘"])
                    backtest.benchmark_return_pct = round((benchmark_exit_price / benchmark_buy_price - 1) * 100, 2)

        backtest.status = "completed"
        backtest.error_message = None
        backtest.calculated_at = utcnow()
        db.commit()
        db.refresh(backtest)
        return backtest

    def run_portfolio_backtest(
        self,
        db: Session,
        report_ids: list[int],
        holding_period_type: str,
        holding_period_value: int,
        buy_trade_date: date | None = None,
        exit_trade_date: date | None = None,
        benchmark_code: str | None = None,
        weight_mode: str = "equal",
        initial_capital: float = 100000.0,
    ) -> dict:
        reports = list(
            db.scalars(
                select(Report)
                .options(joinedload(Report.stock))
                .where(Report.id.in_(report_ids))
                .order_by(Report.id.asc())
            ).unique().all()
        )
        if not reports:
            raise ValueError("未找到可回测的报告")

        effective_buy_date = buy_trade_date or max(report.market_data_cutoff.date() for report in reports)
        details: list[dict] = []
        completed_positions: list[dict] = []

        for report in reports:
            backtest = self.upsert_backtest(db, report.id, holding_period_type, holding_period_value)
            if buy_trade_date is not None:
                backtest.buy_trade_date = buy_trade_date
            db.commit()
            backtest = self.run_backtest(
                db,
                backtest,
                benchmark_code=benchmark_code,
                buy_trade_date=effective_buy_date,
                exit_trade_date=exit_trade_date,
            )

            score = None
            if report.parsed_payload and isinstance(report.parsed_payload, dict):
                score = report.parsed_payload.get("composite_score")

            detail = {
                "report_id": report.id,
                "backtest_id": backtest.id,
                "stock_code": report.stock.code if report.stock else None,
                "stock_name": report.stock.name if report.stock else None,
                "signal": report.signal,
                "composite_score": score,
                "status": backtest.status,
                "buy_trade_date": backtest.buy_trade_date.isoformat() if backtest.buy_trade_date else None,
                "buy_price": report.buy_price,
                "exit_trade_date": backtest.exit_trade_date.isoformat() if backtest.exit_trade_date else None,
                "exit_price": backtest.exit_price,
                "return_pct": backtest.return_pct,
                "benchmark_return_pct": backtest.benchmark_return_pct,
                "weight_pct": None,
                "allocated_capital": None,
                "final_capital": None,
                "error": backtest.error_message,
            }
            details.append(detail)

            if backtest.status != "completed" or report.buy_price is None or backtest.exit_trade_date is None:
                continue

            history = self.market_service.fetch_history(
                report.stock.code,
                effective_buy_date - timedelta(days=30),
                backtest.exit_trade_date + timedelta(days=5),
            )
            if history is None or history.empty:
                continue

            completed_positions.append(
                {
                    "report_id": report.id,
                    "score": float(score) if isinstance(score, (int, float)) else 1.0,
                    "history": history,
                    "buy_trade_date": backtest.buy_trade_date,
                    "buy_price": float(report.buy_price),
                    "exit_trade_date": backtest.exit_trade_date,
                    "final_return_pct": float(backtest.return_pct or 0.0),
                    "detail": detail,
                }
            )

        if not completed_positions:
            return {
                "initial_capital": initial_capital,
                "weight_mode": weight_mode,
                "buy_trade_date": effective_buy_date.isoformat(),
                "exit_trade_date": exit_trade_date.isoformat() if exit_trade_date else None,
                "final_capital": None,
                "final_return_pct": None,
                "benchmark_code": benchmark_code,
                "benchmark_final_capital": None,
                "benchmark_return_pct": None,
                "max_drawdown_pct": None,
                "curve": [],
                "details": details,
            }

        weights = self._build_weights(completed_positions, weight_mode)
        for position, weight in zip(completed_positions, weights):
            allocated = round(initial_capital * weight, 2)
            final_capital = round(allocated * (1 + position["final_return_pct"] / 100), 2)
            position["allocated_capital"] = allocated
            position["final_capital"] = final_capital
            position["weight_pct"] = round(weight * 100, 2)
            position["detail"]["allocated_capital"] = allocated
            position["detail"]["final_capital"] = final_capital
            position["detail"]["weight_pct"] = round(weight * 100, 2)

        curve_dates = self._build_curve_dates(completed_positions)
        curve = []
        for curve_date in curve_dates:
            portfolio_value = round(sum(self._position_value_on_date(position, curve_date) for position in completed_positions), 2)
            curve.append(
                {
                    "date": curve_date.isoformat(),
                    "portfolio_value": portfolio_value,
                    "portfolio_return_pct": round((portfolio_value / initial_capital - 1) * 100, 2),
                }
            )

        benchmark_curve = self._build_benchmark_curve(benchmark_code, effective_buy_date, curve_dates, initial_capital)
        for idx, point in enumerate(curve):
            if benchmark_curve:
                point["benchmark_value"] = benchmark_curve[idx]["benchmark_value"]
                point["benchmark_return_pct"] = benchmark_curve[idx]["benchmark_return_pct"]

        final_capital = curve[-1]["portfolio_value"]
        benchmark_final_capital = benchmark_curve[-1]["benchmark_value"] if benchmark_curve else None
        benchmark_return_pct = benchmark_curve[-1]["benchmark_return_pct"] if benchmark_curve else None

        return {
            "initial_capital": initial_capital,
            "weight_mode": weight_mode,
            "buy_trade_date": effective_buy_date.isoformat(),
            "exit_trade_date": curve[-1]["date"] if curve else None,
            "final_capital": final_capital,
            "final_return_pct": round((final_capital / initial_capital - 1) * 100, 2),
            "benchmark_code": benchmark_code,
            "benchmark_final_capital": benchmark_final_capital,
            "benchmark_return_pct": benchmark_return_pct,
            "max_drawdown_pct": self._compute_max_drawdown_pct(curve),
            "curve": curve,
            "details": details,
        }

    def process_pending(self, db: Session) -> int:
        pending = list(
            db.scalars(
                select(BacktestResult).options(joinedload(BacktestResult.report).joinedload(Report.stock)).where(BacktestResult.status == "pending")
            ).all()
        )
        count = 0
        for item in pending:
            self.run_backtest(db, item)
            count += 1
        return count

    def compare_versions(self, db: Session, prompt_version_ids: list[int], holding_period: int) -> list[dict]:
        rows = []
        for prompt_version_id in prompt_version_ids:
            reports = list(
                db.scalars(
                    select(Report)
                    .options(joinedload(Report.stock), joinedload(Report.prompt_version), joinedload(Report.backtests))
                    .where(Report.prompt_version_id == prompt_version_id)
                    .order_by(Report.generated_at.desc())
                ).unique().all()
            )
            details = []
            completed_returns = []
            completed = 0
            for report in reports:
                backtest = next(
                    (
                        item
                        for item in report.backtests
                        if item.holding_period_type == "trading" and item.holding_period_value == holding_period
                    ),
                    None,
                )
                details.append(
                    {
                        "report_id": report.id,
                        "stock_code": report.stock.code,
                        "stock_name": report.stock.name,
                        "signal": report.signal,
                        "confidence": report.confidence,
                        "return_pct": backtest.return_pct if backtest and backtest.status == "completed" else None,
                        "status": backtest.status if backtest else "missing",
                    }
                )
                if backtest and backtest.status == "completed" and backtest.return_pct is not None:
                    completed += 1
                    completed_returns.append(backtest.return_pct)
            avg_return = round(sum(completed_returns) / len(completed_returns), 2) if completed_returns else None
            win_rate = round(sum(1 for x in completed_returns if x > 0) / len(completed_returns), 4) if completed_returns else None
            prompt_name = reports[0].prompt_version.version if reports else str(prompt_version_id)
            rows.append(
                {
                    "prompt_version_id": prompt_version_id,
                    "prompt_version": prompt_name,
                    "holding_period": holding_period,
                    "avg_return_pct": avg_return,
                    "win_rate": win_rate,
                    "report_total": len(reports),
                    "report_completed": completed,
                    "details": details,
                }
            )
        return rows

    def _resolve_exit_bar(
        self,
        history,
        buy_idx: int,
        period_type: str,
        period_value: int,
        exit_trade_date: date | None = None,
    ):
        if period_type == "fixed":
            if exit_trade_date is None:
                return None
            future = history[history["日期"].dt.date >= exit_trade_date].head(1)
            if future.empty:
                return None
            exit_bar = future.iloc[0]
            return exit_bar["日期"].date(), float(exit_bar["收盘"])

        if period_type == "trading":
            target_idx = buy_idx + period_value - 1
            if target_idx >= len(history.index):
                return None
            exit_bar = history.iloc[target_idx]
            return exit_bar["日期"].date(), float(exit_bar["收盘"])

        buy_trade_date = history.loc[buy_idx]["日期"].date()
        if period_type == "workday":
            target_date = self._add_workdays(buy_trade_date, period_value)
        elif period_type == "calendar":
            target_date = buy_trade_date + timedelta(days=period_value)
        else:
            target_date = buy_trade_date + timedelta(days=period_value)
        future = history[history["日期"].dt.date >= target_date].head(1)
        if future.empty:
            return None
        exit_bar = future.iloc[0]
        return exit_bar["日期"].date(), float(exit_bar["收盘"])

    def _add_workdays(self, start_date: date, workdays: int) -> date:
        current = start_date
        added = 0
        while added < workdays:
            current = current + timedelta(days=1)
            if current.weekday() < 5:
                added += 1
        return current

    def _build_weights(self, completed_positions: list[dict], weight_mode: str) -> list[float]:
        if weight_mode == "score":
            scores = [max(position["score"], 1.0) for position in completed_positions]
            total = sum(scores) or float(len(completed_positions))
            return [score / total for score in scores]
        equal = 1 / len(completed_positions)
        return [equal for _ in completed_positions]

    def _build_curve_dates(self, completed_positions: list[dict]) -> list[date]:
        all_dates: set[date] = set()
        for position in completed_positions:
            frame = position["history"]
            mask = frame["日期"].dt.date.between(position["buy_trade_date"], position["exit_trade_date"])
            all_dates.update(frame.loc[mask, "日期"].dt.date.tolist())
        return sorted(all_dates)

    def _position_value_on_date(self, position: dict, curve_date: date) -> float:
        allocated = float(position["allocated_capital"])
        if curve_date < position["buy_trade_date"]:
            return allocated
        if curve_date > position["exit_trade_date"]:
            return float(position["final_capital"])

        frame = position["history"]
        subset = frame[frame["日期"].dt.date <= curve_date]
        if subset.empty:
            return allocated
        close_price = float(subset.iloc[-1]["收盘"])
        return round(allocated * (close_price / float(position["buy_price"])), 2)

    def _build_benchmark_curve(
        self,
        benchmark_code: str | None,
        effective_buy_date: date,
        curve_dates: list[date],
        initial_capital: float,
    ) -> list[dict]:
        if not benchmark_code or not curve_dates:
            return []

        try:
            benchmark_history = self.market_service.fetch_benchmark_history(
                benchmark_code,
                effective_buy_date - timedelta(days=30),
                curve_dates[-1] + timedelta(days=5),
            )
        except Exception:
            return []

        if benchmark_history is None or benchmark_history.empty:
            return []

        buy_row = benchmark_history[benchmark_history["日期"].dt.date >= effective_buy_date].head(1)
        if buy_row.empty:
            return []

        benchmark_buy_date = buy_row.iloc[0]["日期"].date()
        benchmark_buy_price = float(buy_row.iloc[0]["开盘"])
        curve: list[dict] = []
        for curve_date in curve_dates:
            if curve_date < benchmark_buy_date:
                value = float(initial_capital)
            else:
                subset = benchmark_history[benchmark_history["日期"].dt.date <= curve_date]
                if subset.empty:
                    value = float(initial_capital)
                else:
                    close_price = float(subset.iloc[-1]["收盘"])
                    value = round(initial_capital * (close_price / benchmark_buy_price), 2)
            curve.append(
                {
                    "date": curve_date.isoformat(),
                    "benchmark_value": value,
                    "benchmark_return_pct": round((value / initial_capital - 1) * 100, 2),
                }
            )
        return curve

    def _compute_max_drawdown_pct(self, curve: list[dict]) -> float | None:
        if not curve:
            return None
        peak = float(curve[0]["portfolio_value"])
        max_drawdown = 0.0
        for point in curve:
            value = float(point["portfolio_value"])
            peak = max(peak, value)
            if peak > 0:
                drawdown = (peak - value) / peak
                max_drawdown = max(max_drawdown, drawdown)
        return round(max_drawdown * 100, 2)

    def stats(self, db: Session) -> dict:
        return {
            "backtest_count": db.scalar(select(func.count()).select_from(BacktestResult)) or 0,
            "backtest_completed": db.scalar(
                select(func.count()).select_from(BacktestResult).where(BacktestResult.status == "completed")
            )
            or 0,
        }
