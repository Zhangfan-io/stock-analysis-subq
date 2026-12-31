# -*- coding: utf-8 -*-
"""网格 + 倍投 + 目标止盈（永不割肉）组合回测命令行 —— 直接复用 app 的回测服务与行情缓存。

例：
  # 沪深300 全体成分（items CSV 至少含 code/name 两列）2022-01-04 起，浮盈 50% 才止盈，止盈后以卖出价为锚重新开始
  python scripts/grid_backtest.py --items ../grid-martingale-sim/output/csi300_cons.csv \
      --start 2022-01-04 --end 2026-12-17 --capital 5000000 --grid-gap 0.05 --grid-levels 4 --mult 2 \
      --single-cap 0.05 --init-exposure 0.5 --max-exposure 0.95 --take-profit 0.5 --after-exit reenter \
      --out out_csi300_tp50

  # 永不止盈（take_profit 留空 = None）：纯向下网格建仓 + 一直持有
  python scripts/grid_backtest.py --codes 600519,000858 --start 2024-01-02 --take-profit none --out out_test

输出（--out 目录）：equity_curve.csv（逐日净值 vs 基准）、trades.csv、exits.csv、details.csv、metrics.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from app.services.backtest_service import BacktestService  # noqa: E402
from app.services.best_student import BEST_STUDENT_KEYS  # noqa: E402
from app.services.grid_strategy import GRID_PAYLOAD_KEYS  # noqa: E402
from app.services.market_service import MarketDataService  # noqa: E402

CODE_KEYS = ("code", "stock_code", "代码", "证券代码", "symbol")
NAME_KEYS = ("name", "stock_name", "名称", "证券名称", "股票名称")
SCORE_KEYS = ("score", "composite_score", "评分", "权重", "weight")


def parse_date(s: str | None) -> date | None:
    if s is None or str(s).strip() == "":
        return None
    return datetime.strptime(str(s).strip(), "%Y-%m-%d").date()


def parse_take_profit(s: str | None) -> float | None:
    """None/''/never/none → 永不卖出；'50%' 或 '0.5' → 0.5。"""
    if s is None:
        return None
    t = str(s).strip().lower()
    if t in ("", "none", "null", "never", "no", "永不", "永不卖出"):
        return None
    if t.endswith("%"):
        return float(t[:-1]) / 100.0
    v = float(t)
    return v / 100.0 if v >= 1.5 else v     # 50 → 0.5；0.5 → 0.5


def load_items(items_file: str | None, codes: str | None) -> list[dict]:
    items: list[dict] = []
    if codes:
        for c in codes.split(","):
            c = c.strip()
            if c:
                items.append({"kind": "stock", "stock_code": c, "stock_name": c})
    if items_file:
        with open(items_file, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                low = {(k or "").strip().lower(): v for k, v in row.items()}
                orig = {(k or "").strip(): v for k, v in row.items()}
                code = next((low[k] if k in low else orig[k] for k in CODE_KEYS if (low.get(k) or orig.get(k))), "")
                if not str(code).strip():
                    continue
                name = next((low[k] if k in low else orig[k] for k in NAME_KEYS if (low.get(k) or orig.get(k))), "")
                score = next((low[k] if k in low else orig[k] for k in SCORE_KEYS if (low.get(k) or orig.get(k))), None)
                try:
                    score = float(str(score).replace("%", "")) if score not in (None, "") else None
                except ValueError:
                    score = None
                items.append({"kind": "stock", "stock_code": str(code).strip().zfill(6),
                              "stock_name": (str(name).strip() or str(code).strip()),
                              "composite_score": score})
    # 去重（保留先出现的）
    seen, out = set(), []
    for it in items:
        key = it["stock_code"].zfill(6) if it["stock_code"].isdigit() else it["stock_code"]
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def run_grid_cli(
    *,
    items: list[dict],
    start: date,
    end: date | None = None,
    capital: float = 1_000_000.0,
    benchmark: str | None = "000300",
    granularity: str = "day",
    params: dict | None = None,
    out_dir: str | None = None,
    market: MarketDataService | None = None,
    strategy: str = "grid",
) -> dict:
    svc = BacktestService(market or MarketDataService())
    t0 = time.time()
    if strategy == "best_student":
        res = svc.run_best_student_backtest(
            None, items, buy_trade_date=start, exit_trade_date=end, benchmark_code=benchmark,
            initial_capital=capital, params=params or {}, curve_granularity=granularity,
        )
    else:
        res = svc.run_grid_portfolio_backtest(
            None, items, buy_trade_date=start, exit_trade_date=end, benchmark_code=benchmark,
            initial_capital=capital, params=params or {}, curve_granularity=granularity,
        )
    res["elapsed_seconds"] = round(time.time() - t0, 2)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        pd.DataFrame(res["curve"]).to_csv(os.path.join(out_dir, "equity_curve.csv"), index=False, encoding="utf-8-sig")
        pd.DataFrame(res["trades"]).to_csv(os.path.join(out_dir, "trades.csv"), index=False, encoding="utf-8-sig")
        if "exits" in res:
            pd.DataFrame(res["exits"]).to_csv(os.path.join(out_dir, "exits.csv"), index=False, encoding="utf-8-sig")
        if "reinvests" in res:
            pd.DataFrame(res["reinvests"]).to_csv(os.path.join(out_dir, "reinvests.csv"), index=False, encoding="utf-8-sig")
        if res.get("stock_exits"):
            pd.DataFrame(res["stock_exits"]).to_csv(os.path.join(out_dir, "stock_exits.csv"), index=False, encoding="utf-8-sig")
        if res.get("exit_events"):
            pd.DataFrame(res["exit_events"]).to_csv(os.path.join(out_dir, "exit_events.csv"), index=False, encoding="utf-8-sig")
        if res.get("rebalances"):
            pd.DataFrame(res["rebalances"]).to_csv(os.path.join(out_dir, "rebalances.csv"), index=False, encoding="utf-8-sig")
        pd.DataFrame(res["details"]).to_csv(os.path.join(out_dir, "details.csv"), index=False, encoding="utf-8-sig")
        summary = {k: v for k, v in res.items()
                   if k not in ("curve", "trades", "exits", "reinvests", "stock_exits", "exit_events", "rebalances", "details")}
        summary["n_trades"] = len(res["trades"])
        summary["n_detail_rows"] = len(res["details"])
        with open(os.path.join(out_dir, "metrics.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2, default=str)
    return res


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="网格 + 倍投 + 目标止盈（永不割肉）组合回测（复用 app 回测服务）")
    p.add_argument("--items", help="清单 CSV（至少含 code/name 或 代码/名称 列；可带 score 列用于现金不足时的优先级）")
    p.add_argument("--codes", help="逗号分隔的 6 位股票代码（与 --items 可同时用）")
    p.add_argument("--start", required=True, help="建仓起始日 YYYY-MM-DD（当日收盘定锚、买首层）")
    p.add_argument("--end", default=None, help="回测结束日 YYYY-MM-DD（缺省 = 行情最新交易日）")
    p.add_argument("--capital", type=float, default=1_000_000.0, help="初始资金，默认 100 万")
    p.add_argument("--benchmark", default="000300", help="基准指数代码，默认 000300 沪深300；传 none 关闭")
    p.add_argument("--granularity", default="day", choices=["auto", "day", "week", "month"])
    p.add_argument("--out", default=None, help="输出目录（写 equity_curve.csv / trades.csv / exits.csv / details.csv / metrics.json）")
    # 网格参数（平铺）
    p.add_argument("--grid-gap", type=float, help="网格间距，如 0.05 = 每跌 5%% 买一层")
    p.add_argument("--grid-levels", type=int, help="层数 K（含首层），默认 4")
    p.add_argument("--mult", type=float, help="倍投倍数，默认 2（1 = 等额加仓）")
    p.add_argument("--single-cap", type=float, help="单股成本上限（占初始资金），默认 0.05")
    p.add_argument("--init-exposure", type=float, help="目标初始仓位，默认 0.5")
    p.add_argument("--max-exposure", type=float, help="总仓位上限，默认 0.95")
    p.add_argument("--take-profit", default=None, help="整体浮盈止盈阈值，如 0.5 或 50%%；none = 永不卖出；缺省 0.5")
    p.add_argument("--after-exit", choices=["reenter", "retire"], help="止盈后：reenter 以卖出价为锚重新开始 / retire 不再买")
    p.add_argument("--lot", type=int, help="每手股数，默认 100")
    p.add_argument("--slippage", type=float, help="单边滑点，默认 0.0005")
    p.add_argument("--commission-rate", type=float, help="佣金率，默认 0.00025")
    p.add_argument("--commission-min", type=float, help="最低佣金，默认 5")
    p.add_argument("--no-partial-fill", action="store_true", help="现金不足时整笔跳过（默认按整手部分成交）")
    # 策略选择 & 优等生参数
    p.add_argument("--strategy", default="grid", choices=["grid", "best_student"],
                   help="grid=网格+倍投+目标止盈（默认）；best_student=优等生（固定 N 只等权持有不换仓，实际分红按市值再投）")
    p.add_argument("--hold-years", type=float, help="[优等生] 持有年数，默认 10（结束日缺省 = 买入日 + 持有年数）")
    p.add_argument("--reinvest-target", choices=["all_by_mv", "same_stock", "cash"], default=None,
                   help="[优等生] 实际分红的现金去向：all_by_mv=按当时市值占比再投全部持仓（默认）/ same_stock / cash")
    p.add_argument("--take-profit-pct", default=None, help="[优等生] 组合整体止盈阈值，如 0.5 或 50%%；缺省/ none = 不止盈")
    p.add_argument("--take-profit-fraction", type=float, default=None, help="[优等生] 止盈时卖出比例（默认 1 = 全部清仓转现金）")
    p.add_argument("--trailing-stop-pct", default=None, help="[优等生] 组合级移动止盈：组合净值自最高回撤阈值，如 0.2 或 20%%；缺省 = 不启用")
    p.add_argument("--stock-trailing-stop-pct", default=None, help="[优等生] 个股级移动止盈（盈利保护型，跌破成本不卖）：个股自持有期最高收盘回撤阈值，如 0.25 或 25%%；缺省 = 不启用")
    p.add_argument("--stock-trailing-min-gain", default=None, help="[优等生] 个股级移动止盈激活门槛：个股最高涨幅达到该值后才启用，如 0.3 或 30%%；缺省 0（有过浮盈即可）")
    p.add_argument("--industry-cap", type=float, default=None, help="[优等生] 单行业初始权重上限，如 0.15（需 data/stock_industry.csv）")
    p.add_argument("--rebalance-per-year", type=int, choices=[0, 1, 2, 4, 12], help="[优等生] 每年等权再平衡次数（默认 0 = 不再平衡）")
    return p


def parse_ratio_str(s: str | None) -> float | None:
    """'50%' / '0.5' / '50' → 0.5；none/'' → None。"""
    if s is None:
        return None
    t = str(s).strip().lower()
    if t in ("", "none", "null", "off", "no"):
        return None
    if t.endswith("%"):
        return float(t[:-1]) / 100.0
    v = float(t)
    return v / 100.0 if v >= 1.0 else v


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    items = load_items(args.items, args.codes)
    if not items:
        print("错误：请用 --items 或 --codes 提供至少一只股票", file=sys.stderr)
        return 2
    params: dict = {}
    if args.strategy == "best_student":
        if args.hold_years is not None:
            params["hold_years"] = args.hold_years
        if args.reinvest_target is not None:
            params["reinvest_target"] = args.reinvest_target
        if args.stock_trailing_stop_pct is not None:
            sts = parse_ratio_str(args.stock_trailing_stop_pct)
            if sts is not None:
                params["stock_trailing_stop_pct"] = sts
        if args.stock_trailing_min_gain is not None:
            mg = parse_ratio_str(args.stock_trailing_min_gain)
            if mg is not None:
                params["stock_trailing_min_gain"] = mg
        if args.industry_cap is not None:
            ic = parse_ratio_str(str(args.industry_cap))
            if ic is not None:
                params["industry_cap"] = ic
        if args.take_profit_pct is not None:
            tp = parse_ratio_str(args.take_profit_pct)
            if tp is not None:
                params["take_profit_pct"] = tp
        if args.take_profit_fraction is not None:
            params["take_profit_fraction"] = args.take_profit_fraction
        if args.trailing_stop_pct is not None:
            ts = parse_ratio_str(args.trailing_stop_pct)
            if ts is not None:
                params["trailing_stop_pct"] = ts
        if args.rebalance_per_year is not None:
            params["rebalance_per_year"] = args.rebalance_per_year
    else:
        for key in GRID_PAYLOAD_KEYS:
            if key == "take_profit":
                if args.take_profit is not None:
                    params[key] = parse_take_profit(args.take_profit)
                continue
            if key == "allow_partial_fill":
                if args.no_partial_fill:
                    params[key] = False
                continue
            val = getattr(args, key, None)
            if val is not None:
                params[key] = val
    res = run_grid_cli(
        items=items, start=parse_date(args.start), end=parse_date(args.end), capital=args.capital,
        benchmark=(None if str(args.benchmark).lower() in ("none", "", "off") else args.benchmark),
        granularity=args.granularity, params=params, out_dir=args.out, strategy=args.strategy,
    )
    m = res["metrics"]
    brief = {
        "strategy": res["strategy"], "n_items": len(items), "n_ok": res["eligibility"]["n_ok"],
        "period": f"{res['buy_trade_date']} ~ {res['exit_trade_date']}",
        "final_return_pct": res["final_return_pct"], "annualized_return_pct": res["annualized_return_pct"],
        "benchmark_code": res["benchmark_code"], "benchmark_return_pct": res["benchmark_return_pct"],
        "excess_return_pct": res["excess_return_pct"], "max_drawdown_pct": res["max_drawdown_pct"],
        "elapsed_seconds": res["elapsed_seconds"],
    }
    if args.strategy == "best_student":
        brief.update({"dividend_total": m["dividend_total"], "dividend_reinvested_pct": m["dividend_reinvested_pct"],
                      "n_reinvests": m["n_reinvests"], "positions_n": m["positions_n"], "win_rate_pct": m["win_rate_pct"],
                      "n_stock_exits": m.get("n_stock_exits", 0), "years": m["years"]})
    else:
        brief.update({"avg_exposure_pct": m["avg_exposure_pct"], "n_buy_trades": m["n_buy_trades"],
                      "n_exits": m["n_exits"], "stocks_full_stack": m["stocks_full_stack"],
                      "max_single_cost_pct": m["max_single_cost_pct"]})
    print(json.dumps(brief, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
