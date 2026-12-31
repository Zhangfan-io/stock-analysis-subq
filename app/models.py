from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.utils import utcnow


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )


class PromptVersion(Base, TimestampMixin):
    __tablename__ = "prompt_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.1, nullable=False)
    top_p: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=128000, nullable=False)
    web_search: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    deep_think: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # 用途：backtest=回测用（批量分析/成绩单，只用输入数据+固定输出）；live=当下用（外部 agent 研究流程）；
    # both=通用（两者皆可）。旧库缺列由 init_schema 自动补 'backtest'。
    purpose: Mapped[str] = mapped_column(String(20), default="backtest", server_default="backtest", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    reports: Mapped[list[Report]] = relationship(back_populates="prompt_version")
    batches: Mapped[list[BatchJob]] = relationship(back_populates="prompt_version")


class Stock(Base, TimestampMixin):
    __tablename__ = "stocks"
    __table_args__ = (UniqueConstraint("code", name="uq_stock_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    market: Mapped[str | None] = mapped_column(String(20))
    industry: Mapped[str | None] = mapped_column(String(100))

    reports: Mapped[list[Report]] = relationship(back_populates="stock")
    list_items: Mapped[list[StockListItem]] = relationship(back_populates="stock")


class StockList(Base, TimestampMixin):
    __tablename__ = "stock_lists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)

    items: Mapped[list[StockListItem]] = relationship(back_populates="stock_list", cascade="all, delete-orphan")


class StockListItem(Base):
    __tablename__ = "stock_list_items"
    __table_args__ = (UniqueConstraint("stock_list_id", "stock_id", name="uq_stock_list_item"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stock_list_id: Mapped[int] = mapped_column(ForeignKey("stock_lists.id"), nullable=False)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"), nullable=False)

    stock_list: Mapped[StockList] = relationship(back_populates="items")
    stock: Mapped[Stock] = relationship(back_populates="list_items")


class BatchJob(Base, TimestampMixin):
    __tablename__ = "batch_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prompt_version_id: Mapped[int] = mapped_column(ForeignKey("prompt_versions.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    total_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    success_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stop_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    current_stock_code: Mapped[str | None] = mapped_column(String(20))
    analysis_cutoff: Mapped[datetime | None] = mapped_column(DateTime)

    prompt_version: Mapped[PromptVersion] = relationship(back_populates="batches")
    reports: Mapped[list[Report]] = relationship(back_populates="batch_job")


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"), nullable=False)
    prompt_version_id: Mapped[int] = mapped_column(ForeignKey("prompt_versions.id"), nullable=False)
    batch_job_id: Mapped[int | None] = mapped_column(ForeignKey("batch_jobs.id"))
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    raw_report: Mapped[str | None] = mapped_column(Text)
    parsed_payload: Mapped[dict | None] = mapped_column(JSON)
    signal: Mapped[str | None] = mapped_column(String(20))
    confidence: Mapped[float | None] = mapped_column(Float)
    error_message: Mapped[str | None] = mapped_column(Text)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    market_data_cutoff: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    buy_trade_date: Mapped[date | None] = mapped_column(Date)
    buy_price: Mapped[float | None] = mapped_column(Float)
    # AkShare 日线派生字段 + InfoFetcher/路径等分析归档（JSON；字段名 market_snapshot 为历史兼容）
    market_snapshot: Mapped[dict | None] = mapped_column(JSON)
    user_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    stock: Mapped[Stock] = relationship(back_populates="reports")
    prompt_version: Mapped[PromptVersion] = relationship(back_populates="reports")
    batch_job: Mapped[BatchJob | None] = relationship(back_populates="reports")
    backtests: Mapped[list[BacktestResult]] = relationship(back_populates="report", cascade="all, delete-orphan")


class BacktestResult(Base):
    __tablename__ = "backtest_results"
    __table_args__ = (
        UniqueConstraint(
            "report_id",
            "holding_period_type",
            "holding_period_value",
            name="uq_backtest_period",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"), nullable=False)
    holding_period_type: Mapped[str] = mapped_column(String(20), nullable=False)
    holding_period_value: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    exit_trade_date: Mapped[date | None] = mapped_column(Date)
    exit_price: Mapped[float | None] = mapped_column(Float)
    return_pct: Mapped[float | None] = mapped_column(Float)
    # 同一持有窗口的另外两种退出价口径（主口径仍是 exit_price / return_pct = 到期收盘）：
    # avg_* = 区间每日收盘价等权平均（等价每天卖 1/N 的 TWAP）；high_* = 区间日线最高价（事后理论上限，仅参考）。
    avg_exit_price: Mapped[float | None] = mapped_column(Float)
    avg_return_pct: Mapped[float | None] = mapped_column(Float)
    high_exit_price: Mapped[float | None] = mapped_column(Float)
    high_return_pct: Mapped[float | None] = mapped_column(Float)
    benchmark_return_pct: Mapped[float | None] = mapped_column(Float)  # 新增字段：基准线收益率
    buy_trade_date: Mapped[date | None] = mapped_column(Date)
    buy_price: Mapped[float | None] = mapped_column(Float)
    calculated_at: Mapped[datetime | None] = mapped_column(DateTime)
    error_message: Mapped[str | None] = mapped_column(Text)

    report: Mapped[Report] = relationship(back_populates="backtests")


class Holding(Base, TimestampMixin):
    """一条当前持仓：股票或债券（asset_class）；成本价可空；港股另存成本入账时的 HKDCNY 汇率 (fx_rate)。"""

    __tablename__ = "holdings"
    __table_args__ = (UniqueConstraint("code", name="uq_holdings_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    shares: Mapped[float] = mapped_column(Float, nullable=False)
    cost_price: Mapped[float | None] = mapped_column(Float, nullable=True)  # None = 还没填成本价（只记股数）
    # 成本入账时的港币→人民币汇率（仅港股；None = 未记录，折算时退回当前汇率）
    fx_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    asset_class: Mapped[str] = mapped_column(String(20), default="stock", server_default="stock", nullable=False)  # stock / bond
    buy_date: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class HoldingTrade(Base):
    """持仓交易流水：买入 / 卖出（自动更新持仓与可用资金；港股另存成交时汇率）。"""

    __tablename__ = "holding_trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    side: Mapped[str] = mapped_column(String(10), nullable=False)  # buy / sell
    price: Mapped[float] = mapped_column(Float, nullable=False)
    shares: Mapped[float] = mapped_column(Float, nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    fee: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    fx_rate: Mapped[float | None] = mapped_column(Float, nullable=True)  # 港股：成交时 HKDCNY；A 股为空
    realized_pnl: Mapped[float | None] = mapped_column(Float)  # 卖出已实现盈亏（本币，含费用）
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class PortfolioAccount(Base, TimestampMixin):
    """账户（单行 id=1）：可用资金（人民币）。``trailing_stop_pct`` 为旧字段，保留列但不再使用。"""

    __tablename__ = "portfolio_account"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cash: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    trailing_stop_pct: Mapped[float] = mapped_column(Float, default=0.15, nullable=False)


class PortfolioPolicy(Base, TimestampMixin):
    """投资政策（单行 id=1）：股/债目标比例、单票上限、再平衡与除权提醒设置。"""

    __tablename__ = "portfolio_policy"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stock_target: Mapped[float] = mapped_column(Float, default=0.70, nullable=False)
    bond_target: Mapped[float] = mapped_column(Float, default=0.30, nullable=False)
    single_stock_cap: Mapped[float] = mapped_column(Float, default=0.10, nullable=False)
    single_stock_cap_multiple: Mapped[float] = mapped_column(Float, default=2.0, nullable=False)
    rebalance_rule: Mapped[str] = mapped_column(String(40), default="quarterly_last_trading_day", nullable=False)
    ex_dividend_lookahead_days: Mapped[int] = mapped_column(Integer, default=14, nullable=False)


class Thesis(Base, TimestampMixin):
    """每只持仓的逻辑档案：为什么买、什么情况算逻辑破坏、目标价/估值区间、目标权重。"""

    __tablename__ = "theses"
    __table_args__ = (UniqueConstraint("code", name="uq_theses_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    buy_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    sell_conditions: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    valuation_range: Mapped[str | None] = mapped_column(String(200), nullable=True)
    target_weight: Mapped[float | None] = mapped_column(Float, nullable=True)  # 占总资产比例（0~1）；空 = 按政策等权


class StrategyRevision(Base):
    """策略真源（逻辑档案 theses / 投资政策 policy）每次修改的版本记录：来源 manual 或 agent（采纳提案）。"""

    __tablename__ = "strategy_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target: Mapped[str] = mapped_column(String(16), nullable=False)          # thesis / policy
    code: Mapped[str | None] = mapped_column(String(20), nullable=True)      # thesis 的代码；policy 为空
    changes: Mapped[dict | None] = mapped_column(JSON, nullable=True)        # 本次改动的字段（新值）
    snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)       # 改动后的完整档案/政策；删除为 None
    source: Mapped[str] = mapped_column(String(16), default="manual", nullable=False)  # manual / agent
    report_name: Mapped[str | None] = mapped_column(String(120), nullable=True)        # 来自哪份分析报告（agent）
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class Proposal(Base):
    """Agent 提案（待用户确认）：不改真源，用户采纳后才应用（并写一条 StrategyRevision）。"""

    __tablename__ = "proposals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)            # thesis_update / policy_update
    code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    changes: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence: Mapped[list | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)  # pending / accepted / rejected
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class AlertEvent(Base):
    """提醒事件（收件箱）：确定性规则命中时写入，dedupe_key 唯一防重复；状态 unread/read/acked。"""

    __tablename__ = "alert_events"
    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_alert_dedupe_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(160), nullable=False)
    severity: Mapped[str] = mapped_column(String(4), nullable=False)        # P0 / P1 / P2
    rule_type: Mapped[str] = mapped_column(String(30), nullable=False)      # rebalance / weight_cap / ex_dividend
    code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    period_key: Mapped[str | None] = mapped_column(String(40), nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    facts: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="unread", nullable=False)  # unread / read / acked
    ack_action: Mapped[str | None] = mapped_column(String(16), nullable=True)  # sold / hold / ignored
    ack_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
