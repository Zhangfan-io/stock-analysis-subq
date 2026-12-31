# -*- coding: utf-8 -*-
"""持仓工具的本地 CLI（给 agent / 终端的结构化接口；JSON 输出；不调任何模型 API）。

用法（在 Stock_analysis_subq 目录下）：``python -m app.cli <命令> [选项]``

  evaluate                按实时行情 + 政策 + 逻辑档案 + 分红日历评估一次提醒（等价界面「立即检查」；幂等）
  pending                 待分析任务清单（未处理提醒 / 再平衡日 / 缺逻辑档案、成本、复核 / 待确认提案 / 数据缺口）
  snapshot                当前估值快照（实时行情；持仓、权重、回撤、汇率、数据缺口）
  thesis [--code CODE]    逻辑档案（--code 时附最近变更历史）
  policy                  投资政策 + 下次再平衡日
  alerts [--open]         提醒列表（--open 只看未处理）
  dividends [--days N]    持仓未来 N 天内的除权除息（本地分红事件表，默认 30 天）
  kline-stats --code C    前复权日线的区间统计（现价、区间高/低、距高点回撤、1m/3m/6m/1y 收益；无均线/RSI）
  context [--out]         导出今日上下文到 data/analysis/context_YYYY-MM-DD.md/.json
  report list | show NAME | submit FILE
                          list/show 读报告；submit 校验（schema/状态全覆盖/提案证据）通过才落盘并把提案入库 pending
  proposal list [--status pending|accepted|rejected|all]
  task list | show TASK_ID | submit FILE
                          行业先判分析任务：list/show 读取；submit 校验（单对话≤上限/行业名额/状态齐全）并锁盘

读命令只读不写；写只发生在 ``context``（写上下文文件）、``report submit``（写报告文件 + pending 提案）
与 ``task submit``（锁定任务文件）。
本 CLI 不提供采纳/拒绝提案（由用户在界面决定）、不直接改 theses/policy 真源、不接券商、不下单。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from app.utils import calendar_today


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--today", default=None, help="覆盖今天（YYYY-MM-DD），默认按 Asia/Shanghai 的今天")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="持仓管理工具 CLI（JSON 输出；不调用模型 API）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("evaluate", help="评估一次提醒（实时行情；幂等）")
    _add_common(p)

    p = sub.add_parser("pending", help="待分析任务清单")
    _add_common(p)

    p = sub.add_parser("snapshot", help="当前估值快照（实时行情）")
    _add_common(p)

    p = sub.add_parser("thesis", help="读逻辑档案")
    p.add_argument("--code", default=None)
    _add_common(p)

    p = sub.add_parser("policy", help="投资政策 + 下次再平衡日")
    _add_common(p)

    p = sub.add_parser("alerts", help="提醒列表")
    p.add_argument("--open", action="store_true", help="只看未处理（status != acked）")
    _add_common(p)

    p = sub.add_parser("dividends", help="持仓未来 N 天除权除息")
    p.add_argument("--days", type=int, default=30)
    _add_common(p)

    p = sub.add_parser("kline-stats", help="区间统计（前复权日线；无指标）")
    p.add_argument("--code", required=True)
    _add_common(p)

    p = sub.add_parser("context", help="导出今日上下文")
    p.add_argument("--out", action="store_true", help="写出 data/analysis/context_YYYY-MM-DD.md/.json（默认即写）")
    _add_common(p)

    p_report = sub.add_parser("report", help="分析报告：list / show / submit")
    rsub = p_report.add_subparsers(dest="report_cmd", required=True)
    rp = rsub.add_parser("list", help="列出报告 + 最近复核状态")
    _add_common(rp)
    rp = rsub.add_parser("show", help="读一份报告")
    rp.add_argument("name")
    _add_common(rp)
    rp = rsub.add_parser("submit", help="校验并提交报告文件（通过才落盘 + 提案入库 pending）")
    rp.add_argument("file")
    rp.add_argument("--name", default=None, help="目标报告文件名（默认 report_<date>.md）")
    _add_common(rp)

    p_prop = sub.add_parser("proposal", help="提案列表")
    psub = p_prop.add_subparsers(dest="proposal_cmd", required=True)
    pp = psub.add_parser("list", help="列出提案")
    pp.add_argument("--status", default="all", choices=["pending", "accepted", "rejected", "all"])
    _add_common(pp)

    p_task = sub.add_parser("task", help="行业先判分析任务：list / show / submit")
    tsub = p_task.add_subparsers(dest="task_cmd", required=True)
    tp = tsub.add_parser("list", help="列出分析任务")
    _add_common(tp)
    tp = tsub.add_parser("show", help="查看任务（含分组计划/行业结果/对话/个股判定/汇总）")
    tp.add_argument("task_id")
    _add_common(tp)
    tp = tsub.add_parser("submit", help="校验并锁定任务结果文件（通过才落盘）")
    tp.add_argument("file")
    _add_common(tp)
    return parser


def _resolve_today(args) -> date:
    t = getattr(args, "today", None)
    return date.fromisoformat(t) if t else calendar_today()


def _db():
    from app import models  # noqa: F401 — 确保 metadata 已注册全部表（proposals / strategy_revisions 等）
    from app.database import SessionLocal, init_schema

    init_schema()  # 幂等：旧库启动即补建新表/补列（与 Web 启动一致）
    return SessionLocal()


def _quote_services():
    from app.services.market_service import MarketDataService
    from app.services.quotes import TencentRealtimeQuotes

    q = TencentRealtimeQuotes()
    return MarketDataService(), q


def _alert_service(today: date, valuation=None):
    from app.services.alerts import AlertService, load_trade_calendar

    return AlertService(valuation, calendar=load_trade_calendar(), today_fn=lambda: today)


def _drop_none(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def _dispatch(args) -> dict | list:
    today = _resolve_today(args)
    cmd = args.cmd
    if cmd == "evaluate":
        from app.services.valuation import ValuationService

        market, q = _quote_services()
        val = ValuationService(market, quote_provider=q)
        db = _db()
        try:
            return _alert_service(today, val).evaluate(db, today=today)
        finally:
            db.close()
    if cmd == "pending":
        from app.services.holdings_analysis import pending_tasks

        db = _db()
        try:
            return pending_tasks(db, _alert_service(today), today=today)
        finally:
            db.close()
    if cmd == "snapshot":
        from app.services.valuation import ValuationService

        market, q = _quote_services()
        db = _db()
        try:
            return ValuationService(market, quote_provider=q).snapshot(db, today=today)
        finally:
            db.close()
    if cmd == "thesis":
        from app.services.alerts import thesis_to_dict
        from app.services.codes import normalize_holding_code

        db = _db()
        try:
            svc = _alert_service(today)
            if args.code:
                code = normalize_holding_code(args.code)
                t = next((x for x in svc.list_theses(db) if x.code == code), None)
                return {"code": code, "thesis": thesis_to_dict(t) if t else None,
                        "filled": bool(t and any(getattr(t, k) is not None for k in (
                            "buy_reason", "sell_conditions", "target_price", "valuation_range", "target_weight")))}
            return {"theses": [thesis_to_dict(t) for t in svc.list_theses(db)]}
        finally:
            db.close()
    if cmd == "policy":
        from app.services.alerts import next_rebalance_date, policy_to_dict

        db = _db()
        try:
            svc = _alert_service(today)
            p = svc.get_policy(db)
            return {"policy": policy_to_dict(p), "next_rebalance": next_rebalance_date(today, svc.calendar).isoformat()}
        finally:
            db.close()
    if cmd == "alerts":
        db = _db()
        try:
            snap = _alert_service(today).snapshot(db, today=today)
            alerts = snap["alerts"]
            if args.open:
                alerts = [a for a in alerts if a.get("status") != "acked"]
            return {"today": today.isoformat(), "unread": snap["unread"], "count": len(alerts), "alerts": alerts}
        finally:
            db.close()
    if cmd == "dividends":
        from app.models import Holding
        from app.services.codes import is_hk_code
        from sqlalchemy import select

        db = _db()
        try:
            svc = _alert_service(today)
            rows = []
            for h in db.scalars(select(Holding).order_by(Holding.id.asc())).all():
                if is_hk_code(h.code):
                    continue
                for ev in (svc._dividends().get(h.code) or []):
                    ex = ev.get("ex_date")
                    if isinstance(ex, date) and today <= ex <= today + timedelta(days=max(1, args.days)):
                        rows.append({"code": h.code, "name": h.name, "ex_date": ex.isoformat(),
                                     "days_until": (ex - today).days, "cash_per_share": ev.get("cash_per_share"),
                                     "bonus_per_share": ev.get("bonus_per_share")})
            rows.sort(key=lambda r: (r["ex_date"], r["code"]))
            return {"today": today.isoformat(), "days": args.days, "dividends": rows}
        finally:
            db.close()
    if cmd == "kline-stats":
        from app.services.kline import KlineService
        from app.services.codes import normalize_holding_code

        market, _q = _quote_services()
        code = normalize_holding_code(args.code)
        res = KlineService(market).fetch(code, range_key="all", period="day", today=today)
        bars = res["bars"]
        last = bars[-1]
        high_bar = max(bars, key=lambda b: b["high"])
        low_bar = min(bars, key=lambda b: b["low"])

        def ret(days: int):
            cutoff = today - timedelta(days=days)
            base = next((b["close"] for b in bars if b["date"] >= cutoff.isoformat()), None)
            return round((last["close"] / base - 1) * 100, 2) if base else None

        return {
            "code": res["code"], "currency": res["currency"], "adjust": "qfq", "source": res["source"],
            "as_of": last["date"], "count": len(bars), "last_close": last["close"],
            "high": high_bar["high"], "high_date": high_bar["date"],
            "low": low_bar["low"], "low_date": low_bar["date"],
            "from_high_pct": round((last["close"] / high_bar["high"] - 1) * 100, 2) if high_bar["high"] else None,
            "return_pct": {"1m": ret(30), "3m": ret(91), "6m": ret(182), "1y": ret(365)},
        }
    if cmd == "context":
        from app.services.holdings_analysis import HoldingAnalysisService
        from app.services.valuation import ValuationService

        market, q = _quote_services()
        val = ValuationService(market, quote_provider=q)
        db = _db()
        try:
            res = HoldingAnalysisService(val, _alert_service(today, val)).export_context(db, today=today)
        finally:
            db.close()
        res.pop("markdown", None)
        return res
    if cmd == "report":
        from app.services import holdings_analysis as ha

        if args.report_cmd == "list":
            reports = ha.list_reports()
            return {"reports": reports, "latest_statuses": ha.latest_thesis_statuses(reports)}
        if args.report_cmd == "show":
            return ha.read_report(args.name)
        if args.report_cmd == "submit":
            from app.services.proposals import submit_report

            p = Path(args.file)
            if not p.exists():
                return {"ok": False, "errors": [f"文件不存在：{args.file}"]}
            db = _db()
            try:
                # 默认文件名由报告 front-matter 的 date 决定（report_<date>.md）；--name 可覆盖
                return submit_report(db, p.read_text(encoding="utf-8-sig"), filename=args.name)
            finally:
                db.close()
    if cmd == "task":
        from app.services import analysis_tasks as tasks

        if args.task_cmd == "list":
            return {"tasks": tasks.list_tasks()}
        if args.task_cmd == "show":
            return tasks.load_task(args.task_id)
        if args.task_cmd == "submit":
            p = Path(args.file)
            if not p.exists():
                raise ValueError(f"文件不存在：{args.file}")
            try:
                payload = json.loads(p.read_text(encoding="utf-8-sig"))
            except ValueError as exc:
                raise ValueError("任务文件无法解析为 JSON") from exc
            return tasks.submit_task(payload)
    if cmd == "proposal" and args.proposal_cmd == "list":
        from app.services.proposals import ProposalService

        db = _db()
        try:
            svc = ProposalService(_alert_service(today))
            props = svc.list_proposals(db, status=args.status)
            return {"status": args.status, "count": len(props),
                    "pending": sum(1 for p in props if p.get("status") == "pending"), "proposals": props}
        finally:
            db.close()
    raise ValueError(f"未知命令：{cmd}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = _dispatch(args)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    except Exception as exc:  # noqa: BLE001 — CLI 顶层：把异常变成 JSON，方便 agent 读
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    if isinstance(result, dict) and result.get("ok") is False:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
