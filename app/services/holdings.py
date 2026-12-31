# -*- coding: utf-8 -*-
"""持仓账本（HoldingsService）：持仓 CRUD、买卖流水、可用资金。

估值/行情在 ``valuation.py``，实时行情在 ``quotes.py``，代码规范化在 ``codes.py``，提醒在 ``alerts.py``。
本模块只记账：不动“现在值多少”的算法；港股成交按港币计价，现金（人民币）按成交时汇率折算。
"""
from __future__ import annotations

import math
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Holding, HoldingTrade, PortfolioAccount, Stock
from app.services.codes import (  # noqa: F401  (re-export 供调用方)
    currency_of,
    hk_digits,
    is_hk_code,
    normalize_holding_code,
)
from app.services.quotes import DEFAULT_HKD_CNY, TencentRealtimeQuotes, fetch_hkd_cny  # noqa: F401
from app.services.valuation import (  # noqa: F401
    PEAK_LOOKBACK_DAYS,
    compute_position,
    holding_to_dict,
    summarize_positions,
    trade_to_dict,
)
from app.utils import calendar_today

# A 股交易费用（2023-08-28 起印花税 0.05% 卖出单边；佣金默认万 2.5、最低 5 元；过户费 0.001% 双边）
COMMISSION_RATE = 0.00025
COMMISSION_MIN = 5.0
TRANSFER_FEE_RATE = 0.00001
STAMP_DUTY_RATE = 0.0005

ASSET_CLASSES = ("stock", "bond")


def estimate_trade_fee(side: str, price: float, shares: float) -> float:
    """按 A 股常见费率估算单笔费用：佣金（万 2.5，最低 5 元）+ 过户费（双边）+ 印花税（卖出单边 0.05%）。"""
    amount = float(price) * float(shares)
    if amount <= 0:
        return 0.0
    fee = max(COMMISSION_MIN, amount * COMMISSION_RATE) + amount * TRANSFER_FEE_RATE
    if side == "sell":
        fee += amount * STAMP_DUTY_RATE
    return round(fee, 2)


def _finite_positive(value: object, label: str) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label}必须是数字") from None
    if not math.isfinite(v) or v <= 0:
        raise ValueError(f"{label}必须大于 0")
    return v


def _clean_asset_class(value: object) -> str:
    v = str(value or "stock").strip().lower()
    if v not in ASSET_CLASSES:
        raise ValueError("asset_class 只能是 stock（股票）或 bond（债券）")
    return v


class HoldingsService:
    """持仓账本 + 可用资金；港股成本按入账时汇率保存（holding.fx_rate）。"""

    def __init__(self, quote_provider=None):
        self.quote_provider = quote_provider

    def _hkd_cny(self) -> float:
        return fetch_hkd_cny(self.quote_provider) or DEFAULT_HKD_CNY

    # ── 账户 ────────────────────────────────────────────────────────────────
    def get_account(self, db: Session) -> PortfolioAccount:
        acc = db.get(PortfolioAccount, 1)
        if acc is None:
            acc = PortfolioAccount(id=1, cash=0.0)
            db.add(acc)
            db.commit()
            db.refresh(acc)
        return acc

    def update_account(self, db: Session, *, cash: float | None = None, cash_delta: float | None = None) -> PortfolioAccount:
        acc = self.get_account(db)
        if cash is not None:
            try:
                c = float(cash)
            except (TypeError, ValueError):
                raise ValueError("可用资金必须是数字") from None
            if not math.isfinite(c) or c < 0:
                raise ValueError("可用资金不能为负")
            acc.cash = round(c, 2)
        if cash_delta is not None:
            try:
                delta = float(cash_delta)
            except (TypeError, ValueError):
                raise ValueError("转账金额必须是数字") from None
            if not math.isfinite(delta) or delta == 0:
                raise ValueError("转账金额必须大于 0（转入为正、取出为负）")
            new_cash = acc.cash + delta
            if new_cash < -1e-6:
                raise ValueError(f"可用资金不足：当前可用 {acc.cash:,.2f} 元，无法取出 {abs(delta):,.2f} 元")
            acc.cash = round(max(new_cash, 0.0), 2)
        db.commit()
        db.refresh(acc)
        return acc

    # ── 名称 ────────────────────────────────────────────────────────────────
    @staticmethod
    def _lookup_name(db: Session, code: str) -> str | None:
        if is_hk_code(code):
            return None
        st = db.scalar(select(Stock).where(Stock.code == code))
        return st.name if (st and st.name) else None

    # ── 持仓 CRUD ───────────────────────────────────────────────────────────
    def list_holdings(self, db: Session) -> list[Holding]:
        return list(db.scalars(select(Holding).order_by(Holding.id.asc())).all())

    def add_holding(self, db: Session, *, code: str, name: str | None = None, shares: float,
                    cost_price: float | None = None, buy_date: date | None = None,
                    note: str | None = None, asset_class: str = "stock") -> Holding:
        code = normalize_holding_code(code)
        if db.scalar(select(Holding).where(Holding.code == code)) is not None:
            raise ValueError(f"持仓里已有 {code}（用「买入 / 卖出」调整数量成本，或直接编辑）")
        shares_v = _finite_positive(shares, "持仓股数")
        cost_v = None if cost_price is None else round(_finite_positive(cost_price, "成本价"), 4)
        fx_rate = self._hkd_cny() if (is_hk_code(code) and cost_v is not None) else None
        name_v = (name or "").strip() or self._lookup_name(db, code) or code
        h = Holding(code=code, name=name_v[:100], shares=round(shares_v, 4), cost_price=cost_v, fx_rate=fx_rate,
                    asset_class=_clean_asset_class(asset_class), buy_date=buy_date,
                    note=(note or "").strip() or None)
        db.add(h)
        db.commit()
        db.refresh(h)
        return h

    def update_holding(self, db: Session, holding_id: int, changes: dict) -> Holding:
        h = db.get(Holding, holding_id)
        if h is None:
            raise ValueError("持仓不存在")
        if "shares" in changes and changes["shares"] is not None:
            h.shares = round(_finite_positive(changes["shares"], "持仓股数"), 4)
        if "cost_price" in changes:
            old_cost = h.cost_price
            new_cost = None if changes["cost_price"] is None else round(_finite_positive(changes["cost_price"], "成本价"), 4)
            h.cost_price = new_cost
            if is_hk_code(h.code):
                if new_cost is None:
                    h.fx_rate = None
                elif new_cost != old_cost or h.fx_rate is None:
                    h.fx_rate = self._hkd_cny()  # 成本新填/改变时按当天汇率记成本汇率
        if "name" in changes:
            nm = (changes["name"] or "").strip()
            if nm:
                h.name = nm[:100]
        if "asset_class" in changes and changes["asset_class"] is not None:
            h.asset_class = _clean_asset_class(changes["asset_class"])
        if "buy_date" in changes:
            h.buy_date = changes["buy_date"]
        if "note" in changes:
            h.note = (changes["note"] or "").strip() or None
        db.commit()
        db.refresh(h)
        return h

    def delete_holding(self, db: Session, holding_id: int) -> None:
        h = db.get(Holding, holding_id)
        if h is None:
            raise ValueError("持仓不存在")
        db.delete(h)
        db.commit()

    # ── 买入 / 卖出 ─────────────────────────────────────────────────────────
    def apply_trade(self, db: Session, *, code: str, side: str, price: float, shares: float,
                    fee: float | None = None, trade_date: date | None = None, name: str | None = None,
                    note: str | None = None) -> HoldingTrade:
        code = normalize_holding_code(code)
        side = (side or "").strip().lower()
        if side not in ("buy", "sell"):
            raise ValueError("side 只能是 buy 或 sell")
        price_v = _finite_positive(price, "成交价")
        shares_v = _finite_positive(shares, "成交数量")
        if fee is None:
            fee_v = estimate_trade_fee(side, price_v, shares_v)
        else:
            try:
                fee_v = float(fee)
            except (TypeError, ValueError):
                raise ValueError("手续费必须是数字") from None
            if not math.isfinite(fee_v) or fee_v < 0:
                raise ValueError("手续费不能为负")
            fee_v = round(fee_v, 2)
        trade_day = trade_date or calendar_today()
        acc = self.get_account(db)
        amount = round(price_v * shares_v, 2)
        holding = db.scalar(select(Holding).where(Holding.code == code))
        hk = is_hk_code(code)
        fx = self._hkd_cny() if hk else 1.0  # 现金账户是人民币；港股成交按港币计价、按实时汇率折人民币

        if side == "buy":
            total = amount + fee_v
            funds = round(total * fx, 2)
            if funds > acc.cash + 1e-6:
                conv = f"（港股 {total:,.2f} × 汇率 {fx:.4f}）" if hk else ""
                raise ValueError(
                    f"可用资金不足：买入需 {funds:,.2f} 元{conv}（含费用 {fee_v:,.2f}），当前可用 {acc.cash:,.2f} 元"
                )
            if holding is not None:
                if holding.cost_price is not None:
                    old_total = holding.shares * holding.cost_price
                    new_shares = holding.shares + shares_v
                    holding.cost_price = round((old_total + total) / new_shares, 4)
                    if hk:
                        old_fx = holding.fx_rate if holding.fx_rate else fx
                        holding.fx_rate = round((old_total * old_fx + total * fx) / (old_total + total), 6)
                    holding.shares = round(new_shares, 4)
                else:
                    holding.shares = round(holding.shares + shares_v, 4)
                if name and name.strip():
                    holding.name = name.strip()[:100]
                if holding.buy_date is None:
                    holding.buy_date = trade_day
                resolved_name = holding.name
            else:
                resolved_name = (name or "").strip() or self._lookup_name(db, code) or code
                holding = Holding(
                    code=code, name=resolved_name[:100], shares=round(shares_v, 4),
                    cost_price=round(total / shares_v, 4), fx_rate=(fx if hk else None),
                    asset_class="stock", buy_date=trade_day, note=None,
                )
                db.add(holding)
            acc.cash = round(max(acc.cash - funds, 0.0), 2)
            realized = None
        else:
            if holding is None:
                raise ValueError(f"未持有 {code}，无法卖出")
            if shares_v > holding.shares + 1e-6:
                raise ValueError(f"卖出数量超过持仓：持有 {holding.shares:g} 股，试图卖出 {shares_v:g} 股")
            resolved_name = holding.name
            realized = round((price_v - holding.cost_price) * shares_v - fee_v, 2) if holding.cost_price is not None else None
            remaining = holding.shares - shares_v
            if remaining <= 1e-6:
                db.delete(holding)
            else:
                holding.shares = round(remaining, 4)
            acc.cash = round(acc.cash + round((amount - fee_v) * fx, 2), 2)

        trade = HoldingTrade(
            code=code, name=resolved_name[:100], side=side, price=round(price_v, 4), shares=round(shares_v, 4),
            amount=amount, fee=fee_v, fx_rate=(fx if hk else None), realized_pnl=realized,
            trade_date=trade_day, note=(note or "").strip() or None,
        )
        db.add(trade)
        db.commit()
        db.refresh(trade)
        return trade

    def list_trades(self, db: Session, limit: int = 100) -> list[HoldingTrade]:
        return list(db.scalars(select(HoldingTrade).order_by(HoldingTrade.id.desc()).limit(limit)).all())
