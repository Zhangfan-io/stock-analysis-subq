# -*- coding: utf-8 -*-
"""导出今日持仓分析上下文（data/analysis/context_YYYY-MM-DD.md/.json），并打印给 agent 的提示词。

用法（项目根目录）：
    .venv\\Scripts\\python.exe scripts\\export_holdings_context.py
然后把你自己的 agent（OpenCode / Codex / Claude Code…）指向手册与上下文，让它把报告写到 data/analysis/report_YYYY-MM-DD.md。
不调用任何模型 API、不存密钥、不改数据库（只读持仓/政策/逻辑档案/提醒并写本地上下文文件）。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.database import SessionLocal  # noqa: E402
from app.services.alerts import AlertService, load_trade_calendar  # noqa: E402
from app.services.holdings_analysis import HoldingAnalysisService  # noqa: E402
from app.services.market_service import MarketDataService  # noqa: E402
from app.services.quotes import TencentRealtimeQuotes  # noqa: E402
from app.services.valuation import ValuationService  # noqa: E402


def main() -> None:
    quotes = TencentRealtimeQuotes()
    valuation = ValuationService(MarketDataService(), quote_provider=quotes)
    alerts = AlertService(valuation, calendar=load_trade_calendar())
    svc = HoldingAnalysisService(valuation, alerts)
    db = SessionLocal()
    try:
        res = svc.export_context(db)
    finally:
        db.close()
    print(f"上下文已导出：{res['context_rel']}（JSON：{res['json_rel']}）")
    print(f"持仓 {res['items']} 只 · 未处理提醒 {res['alerts']} 条")
    for w in res.get("warnings") or []:
        print(f"  ! {w}")
    print("\n把下面这段发给你的 agent（OpenCode / Codex / Claude Code 均可）：\n")
    print(res["prompt"])


if __name__ == "__main__":
    main()
