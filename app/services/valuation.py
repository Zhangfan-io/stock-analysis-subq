# -*- coding: utf-8 -*-
"""估值（唯一“现在值多少”的出口）：纯函数 compute_position / summarize_positions + ValuationService.snapshot。

口径：
- 现价/昨收：有实时行情用实时，否则用日线最后一根/前一根收盘；
- 持有期最高收盘：买入日以来（没填买入日按近一年）前复权日线最高收盘，再把实时价算进去；
- 自高点回撤 = 现价 ÷ 持有期最高收盘 − 1（只展示，不是提醒规则）；
- 成本价为空时成本/盈亏字段为 None；
- 港股：市值按今日汇率折人民币；成本按入账日汇率 (holding.fx_rate) 折人民币（未记录则退回今日汇率），
  所以人民币盈亏包含汇兑损益；
- 组合汇总一律人民币口径。
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Holding, HoldingTrade, PortfolioAccount
from app.services.codes import currency_of, hk_digits, is_hk_code
from app.services.quotes import DEFAULT_HKD_CNY
from app.utils import calendar_today, standardize_zh_a_daily_df

PEAK_LOOKBACK_DAYS = 365  # 没填买入日时，「持有期最高价」按最近一年算


def _clean_bars(bars: pd.DataFrame | None) -> pd.DataFrame:
    if bars is None or len(bars) == 0:
        return pd.DataFrame()
    d = bars.copy()
    if "收盘" not in d.columns:
        d = standardize_zh_a_daily_df(d)
    if d.empty or "日期" not in d.columns or "收盘" not in d.columns:
        return pd.DataFrame()
    d = d.copy()
    d["日期"] = pd.to_datetime(d["日期"], errors="coerce")
    d["收盘"] = pd.to_numeric(d["收盘"], errors="coerce")
    d = d.dropna(subset=["日期", "收盘"]).sort_values("日期").drop_duplicates(subset=["日期"], keep="last")
    return d.reset_index(drop=True)


def compute_position(
    *,
    holding_id: int | None,
    code: str,
    name: str,
    shares: float,
    cost_price: float | None,
    buy_date: date | None,
    note: str | None,
    bars: pd.DataFrame | None,
    today: date | None = None,
    quote_source: str | None = None,
    quote_error: str | None = None,
    currency: str = "CNY",
    fx_rate: float | None = 1.0,
    cost_fx_rate: float | None = None,
    realtime: dict | None = None,
    asset_class: str = "stock",
) -> dict:
    """单只持仓的盯市指标（纯函数，无网络）。"""
    today = today or calendar_today()
    shares = float(shares)
    cost_price = None if cost_price is None else float(cost_price)
    fx = float(fx_rate) if (currency != "CNY" and fx_rate) else 1.0
    cost_fx = float(cost_fx_rate) if (currency != "CNY" and cost_fx_rate) else fx
    cost_amount = (shares * cost_price) if cost_price is not None else None
    out: dict = {
        "id": holding_id,
        "code": code,
        "name": name,
        "asset_class": asset_class or "stock",
        "shares": shares,
        "cost_price": cost_price,
        "cost_amount": round(cost_amount, 2) if cost_amount is not None else None,
        "cost_amount_cny": round(cost_amount * cost_fx, 2) if cost_amount is not None else None,
        "buy_date": buy_date.isoformat() if buy_date else None,
        "note": note,
        "currency": currency,
        "fx_rate": round(fx, 4) if currency != "CNY" else None,
        "cost_fx_rate": round(cost_fx, 4) if (currency != "CNY" and cost_price is not None) else None,
        "price": None,
        "prev_close": None,
        "quote_date": None,
        "quote_time": None,
        "quote_source": quote_source,
        "realtime": False,
        "change_pct": None,
        "today_pnl": None,
        "today_pnl_cny": None,
        "market_value": None,
        "market_value_cny": None,
        "pnl": None,
        "pnl_cny": None,
        "pnl_pct": None,
        "peak_price": None,
        "peak_date": None,
        "drawdown_pct": None,
        "holding_days": (today - buy_date).days if buy_date else None,
        "weight_pct": None,
        "quote_error": quote_error,
    }

    d = _clean_bars(bars)
    if not d.empty:
        d = d[d["日期"].dt.date <= today]
        start = buy_date or (today - timedelta(days=PEAK_LOOKBACK_DAYS))
        d = d[d["日期"].dt.date >= start]

    rt = realtime if isinstance(realtime, dict) else None
    rt_price = rt_prev = None
    if rt is not None:
        try:
            p = float(rt.get("price"))
            if p > 0:
                rt_price = p
        except (TypeError, ValueError):
            rt_price = None
        try:
            pc = rt.get("prev_close")
            if pc is not None:
                pc = float(pc)
                if pc > 0:
                    rt_prev = pc
        except (TypeError, ValueError):
            rt_prev = None

    if d.empty and rt_price is None:
        out["quote_error"] = quote_error or "暂无行情"
        return out

    bar_price = bar_prev = bar_date = peak_price = peak_date = None
    if not d.empty:
        last = d.iloc[-1]
        bar_price = float(last["收盘"])
        bar_prev = float(d.iloc[-2]["收盘"]) if len(d) >= 2 else bar_price
        bar_date = last["日期"].strftime("%Y-%m-%d")
        peak_idx = d["收盘"].idxmax()
        peak_price = float(d.loc[peak_idx, "收盘"])
        peak_date = d.loc[peak_idx, "日期"].strftime("%Y-%m-%d")

    if rt_price is not None:
        price = rt_price
        prev_close = rt_prev if rt_prev is not None else (bar_prev if bar_prev is not None else rt_price)
        quote_date = today.isoformat()
        realtime_used = True
        quote_time = rt.get("quote_time")
    else:
        price = bar_price
        prev_close = bar_prev
        quote_date = bar_date
        realtime_used = False
        quote_time = None

    if peak_price is None or price > peak_price:
        peak_price = price
        peak_date = quote_date

    market_value = shares * price
    market_value_cny = market_value * fx
    pnl = (market_value - cost_amount) if cost_amount is not None else None
    pnl_cny = (market_value_cny - cost_amount * cost_fx) if cost_amount is not None else None
    drawdown_pct = (price / peak_price - 1.0) * 100.0 if peak_price and peak_price > 0 else 0.0
    out.update(
        {
            "price": round(price, 4),
            "prev_close": round(prev_close, 4),
            "quote_date": quote_date,
            "quote_time": quote_time,
            "realtime": realtime_used,
            "change_pct": round((price / prev_close - 1.0) * 100.0, 2) if prev_close > 0 else None,
            "today_pnl": round(shares * (price - prev_close), 2),
            "today_pnl_cny": round(shares * (price - prev_close) * fx, 2),
            "market_value": round(market_value, 2),
            "market_value_cny": round(market_value_cny, 2),
            "pnl": round(pnl, 2) if pnl is not None else None,
            "pnl_cny": round(pnl_cny, 2) if pnl_cny is not None else None,
            "pnl_pct": round((pnl / cost_amount) * 100.0, 2) if (pnl is not None and cost_amount and cost_amount > 0) else None,
            "peak_price": round(peak_price, 4),
            "peak_date": peak_date,
            "drawdown_pct": round(drawdown_pct, 2),
            "note": note,
            "quote_error": None,
        }
    )
    return out


def _cny(item: dict, key: str):
    """取折合人民币字段；没有时退回本币字段（兼容只给本币的简单 dict）。"""
    v = item.get(key + "_cny")
    return v if v is not None else item.get(key)


def summarize_positions(items: list[dict], cash: float) -> dict:
    """账户汇总（人民币口径；同时回填每只持仓的 weight_pct）。"""
    cash = float(cash or 0.0)
    market_value = sum(float(_cny(i, "market_value") or 0.0) for i in items)
    total_cost = sum(float(_cny(i, "cost_amount") or 0.0) for i in items)
    total_pnl = sum(float(_cny(i, "pnl") or 0.0) for i in items)
    today_pnl = sum(float(_cny(i, "today_pnl") or 0.0) for i in items)
    total_assets = market_value + cash
    by_class: dict[str, float] = {}
    for i in items:
        cls = i.get("asset_class") or "stock"
        by_class[cls] = by_class.get(cls, 0.0) + float(_cny(i, "market_value") or 0.0)
    for i in items:
        mv = _cny(i, "market_value")
        i["weight_pct"] = round((float(mv) / total_assets) * 100.0, 2) if (mv is not None and total_assets > 0) else None
    return {
        "total_assets": round(total_assets, 2),
        "market_value": round(market_value, 2),
        "cash": round(cash, 2),
        "total_cost": round(total_cost, 2),
        "total_pnl": round(total_pnl, 2),
        "total_pnl_pct": round((total_pnl / total_cost) * 100.0, 2) if total_cost > 0 else None,
        "today_pnl": round(today_pnl, 2),
        "position_pct": round((market_value / total_assets) * 100.0, 2) if total_assets > 0 else 0.0,
        "by_class": {k: round(v, 2) for k, v in by_class.items()},
        "count": len(items),
        "missing_quotes": sum(1 for i in items if i.get("price") is None),
        "cost_missing": sum(1 for i in items if i.get("cost_price") is None),
    }


def holding_to_dict(h: Holding) -> dict:
    return {
        "id": h.id,
        "code": h.code,
        "name": h.name,
        "shares": h.shares,
        "cost_price": h.cost_price,
        "asset_class": h.asset_class or "stock",
        "buy_date": h.buy_date.isoformat() if h.buy_date else None,
        "note": h.note,
    }


def trade_to_dict(t: HoldingTrade) -> dict:
    return {
        "id": t.id,
        "code": t.code,
        "name": t.name,
        "side": t.side,
        "price": t.price,
        "shares": t.shares,
        "amount": t.amount,
        "fee": t.fee,
        "fx_rate": t.fx_rate,
        "realized_pnl": t.realized_pnl,
        "trade_date": t.trade_date.isoformat() if t.trade_date else None,
        "note": t.note,
        "created_at": t.created_at.isoformat(sep=" ") if t.created_at else None,
    }


class ValuationService:
    """快照 = 持仓 + 实时行情 + 日线峰值 + 汇率；页面/提醒/K 线都只读它。"""

    def __init__(self, market=None, quote_provider=None):
        self.market = market
        self.quote_provider = quote_provider

    def _fetch_bars(self, code: str, start: date, end: date) -> tuple[pd.DataFrame | None, str | None, str | None]:
        if self.market is None:
            return None, None, "未配置行情服务"
        try:
            if is_hk_code(code):
                fn = getattr(self.market, "fetch_hk_history_with_source", None)
                if fn is None:
                    return None, None, "行情服务不支持港股"
                frame, source = fn(hk_digits(code), start, end)
            else:
                frame, source = self.market.fetch_history_with_source(code, start, end)
            return frame, source, None
        except Exception as exc:
            return None, None, f"行情拉取失败：{type(exc).__name__}: {str(exc)[:120]}"

    def _fetch_quotes(self, codes: list[str]) -> dict:
        if self.quote_provider is None or not codes:
            return {}
        try:
            res = self.quote_provider.fetch(list(codes))
            return res if isinstance(res, dict) else {}
        except Exception:
            return {}

    def snapshot(self, db: Session, today: date | None = None) -> dict:
        today = today or calendar_today()
        acc = db.get(PortfolioAccount, 1)
        cash = float(acc.cash) if acc else 0.0
        holdings = list(db.scalars(select(Holding).order_by(Holding.id.asc())).all())
        quotes = self._fetch_quotes([h.code for h in holdings])
        qmap = quotes.get("quotes") or {}
        fx_raw = (quotes.get("fx") or {}).get("HKDCNY")
        try:
            fx_val = float(fx_raw) if fx_raw else None
        except (TypeError, ValueError):
            fx_val = None
        fx_source = "腾讯实时" if fx_val else "默认"
        fx_rate = fx_val or DEFAULT_HKD_CNY
        items: list[dict] = []
        for h in holdings:
            start = h.buy_date or (today - timedelta(days=PEAK_LOOKBACK_DAYS))
            if start > today:
                start = today
            bars, source, err = self._fetch_bars(h.code, start, today)
            ccy = currency_of(h.code)
            items.append(
                compute_position(
                    holding_id=h.id, code=h.code, name=h.name, shares=h.shares, cost_price=h.cost_price,
                    buy_date=h.buy_date, note=h.note, asset_class=h.asset_class or "stock",
                    bars=bars, today=today, quote_source=source, quote_error=err, currency=ccy,
                    fx_rate=(fx_rate if ccy != "CNY" else 1.0),
                    cost_fx_rate=(h.fx_rate if ccy != "CNY" else None),
                    realtime=qmap.get(h.code),
                )
            )
        summary = summarize_positions(items, cash)
        trades = list(db.scalars(select(HoldingTrade).order_by(HoldingTrade.id.desc()).limit(100)).all())
        return {
            "as_of": today.isoformat(),
            "account": {"cash": round(cash, 2)},
            "fx": {"HKDCNY": round(fx_rate, 4), "source": fx_source},
            "summary": summary,
            "items": items,
            "trades": [trade_to_dict(t) for t in trades],
        }
