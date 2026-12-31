from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator


class PromptVersionCreate(BaseModel):
    version: str
    name: str
    template: str
    model_name: str = "deepseek-v4-pro"
    temperature: float = Field(default=0.1, ge=0, le=2)
    top_p: float = Field(default=1.0, ge=0, le=1)
    max_tokens: int = Field(default=128000)
    web_search: bool = False
    deep_think: bool = True
    # 用途：backtest=回测用（批量分析/成绩单）；live=当下用（外部 agent 流程，不进成绩单）；both=通用。
    # 省略时：新建默认 backtest，更新保留原值。
    purpose: str | None = Field(default=None, pattern="^(backtest|live|both)$")
    status: str = Field(default="draft", pattern="^(draft|active|archived)$")
    is_active: bool = False


class StockImportText(BaseModel):
    content: str
    list_name: str | None = None
    description: str | None = None
    list_id: int | None = None
    append_to_list: bool = False


class StockListCreate(BaseModel):
    name: str = Field(min_length=1)
    description: str | None = None
    stock_ids: list[int] = []
    source: str = "manual"

    @field_validator("name")
    @classmethod
    def strip_list_name(cls, v: str) -> str:
        s = (v or "").strip()
        if not s:
            raise ValueError("列表名称不能为空")
        return s


class StockListUpdate(BaseModel):
    """只改给了的字段。"""

    name: str | None = None
    description: str | None = None

    @field_validator("name")
    @classmethod
    def strip_list_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("列表名称不能为空")
        return s


class BatchAnalyzeRequest(BaseModel):
    prompt_version_id: int
    stock_ids: list[int] = Field(min_length=1)
    analysis_cutoff: datetime | None = None

    @field_validator("stock_ids")
    @classmethod
    def validate_batch_stock_limit(cls, v: list[int]) -> list[int]:
        from app.config import get_settings

        unique = list(dict.fromkeys(v))
        max_n = get_settings().max_batch_analyze_stocks
        if max_n is not None and len(unique) > max_n:
            raise ValueError(f"批量分析最多允许 {max_n} 只股票（AI token 成本控制）")
        return unique


class FilterListRequest(BaseModel):
    name: str = Field(min_length=1)
    signal: str | None = None
    min_confidence: float | None = Field(default=None, ge=0, le=1)
    min_score: float | None = None
    prompt_version_id: int | None = None
    result_filename: str | None = None

    @field_validator("name")
    @classmethod
    def strip_filter_list_name(cls, v: str) -> str:
        s = (v or "").strip()
        if not s:
            raise ValueError("列表名称不能为空")
        return s


class ReportNotePatch(BaseModel):
    user_note: str | None = None


class StockIdsPayload(BaseModel):
    stock_ids: list[int] = []


class ReportIdsPayload(BaseModel):
    report_ids: list[int] = []


class ManualBacktestRequest(BaseModel):
    report_id: int
    holding_period_type: str = Field(pattern="^(trading|workday|fixed|calendar)$")
    holding_period_value: int = Field(ge=1, le=750)
    buy_trade_date: date | None = None
    exit_trade_date: date | None = None
    benchmark_code: str | None = None
    # 卖出价口径：close=到期收盘（主口径）；avg=区间每日收盘均价；high=区间日线最高价（仅参考）
    exit_mode: str = Field(default="close", pattern="^(close|avg|high)$")


class GridBacktestRequest(BaseModel):
    """网格 + 倍投 + 目标止盈组合回测（POST /api/backtests/grid/run）。

    - ``codes`` 直接给 6 位股票代码（快捷方式），或 ``line_items`` 给 [{"kind":"stock","stock_code":..,"composite_score":..}]
      或 [{"kind":"report","report_id":..}]（取报告所属股票）。
    - 网格参数可平铺传（grid_gap / grid_levels / mult / single_cap / init_exposure / max_exposure / take_profit /
      after_exit / lot / slippage / commission_rate / commission_min / allow_partial_fill ...），也可放 ``grid_params`` 字典。
      平铺字段缺省 = 用默认值；``take_profit`` 想设「永不卖出」请放进 ``grid_params: {"take_profit": null}``。
    """

    buy_trade_date: date
    exit_trade_date: date | None = None
    initial_capital: float = Field(default=1_000_000.0, gt=0)
    benchmark_code: str | None = None
    curve_granularity: str = "auto"
    codes: list[str] = []
    line_items: list[dict] = []
    grid_params: dict | None = None
    grid_gap: float | None = None
    grid_levels: int | None = None
    mult: float | None = None
    single_cap: float | None = None
    init_exposure: float | None = None
    max_exposure: float | None = None
    take_profit: float | None = None
    after_exit: str | None = None
    lot: int | None = None
    commission_rate: float | None = None
    commission_min: float | None = None
    transfer_rate: float | None = None
    stamp_old: float | None = None
    stamp_new: float | None = None
    slippage: float | None = None
    allow_partial_fill: bool | None = None


class BestStudentRequest(BaseModel):
    """优等生策略回测（POST /api/backtests/best-student/run）。

    固定 N 只（清单里的全部股票）等权买入后不换仓；**实际分红**在除权除息日按每股现金/送转入账（红利税按持有期），
    现金按当时市值占比再买入全部持仓（``reinvest_target`` 默认 all_by_mv）；持有 ``hold_years`` 年（默认 10；给了
    ``exit_trade_date`` 以它为准）。可选个股/组合移动止盈、组合止盈、定期再平衡、单行业权重上限。
    """

    buy_trade_date: date
    exit_trade_date: date | None = None
    initial_capital: float = Field(default=1_000_000.0, gt=0)
    benchmark_code: str | None = None
    curve_granularity: str = "auto"
    codes: list[str] = []
    line_items: list[dict] = []
    best_student_params: dict | None = None
    hold_years: float | None = None
    reinvest_target: str | None = None          # 分红现金去向：all_by_mv（默认，按市值占比再投全部持仓）/ same_stock / cash
    commission_rate: float | None = None
    commission_min: float | None = None
    transfer_rate: float | None = None
    slippage: float | None = None
    # 可选退出/再平衡规则（缺省都不启用 = 持有到期不止盈、不再平衡）
    take_profit_pct: float | None = None        # 组合整体累计收益 >= 该值（0.5 = +50%）→ 止盈
    take_profit_fraction: float | None = None   # 止盈卖出比例，默认 1 = 全部清仓转现金
    trailing_stop_pct: float | None = None      # 组合级移动止盈：净值自最高回撤 >= 该值 → 全部清仓转现金
    stock_trailing_stop_pct: float | None = None  # 个股级移动止盈：个股自持有期最高回撤 >= 该值 → 卖出该股（钱留现金）
    stock_trailing_min_gain: float | None = None  # 个股级移动止盈激活门槛：个股最高涨幅 >= 该值才启用（默认 0）
    industry_cap: float | None = None           # 单行业初始权重上限（如 0.15）
    rebalance_per_year: int | None = None       # 定期等权再平衡次数/年（0 = 不再平衡）


class HoldingCreate(BaseModel):
    """添加一条持仓（个人持仓管理，不做择时）。``cost_price`` 可空（只记股数，盈亏显示「—」）；
    ``asset_class``：stock（股票，默认）/ bond（债券）。港股代码写 ``02601.HK`` / ``hk02601``。"""

    code: str
    name: str | None = None
    shares: float = Field(gt=0)
    cost_price: float | None = Field(default=None, gt=0)
    asset_class: str = Field(default="stock", pattern="^(stock|bond)$")
    buy_date: date | None = None
    note: str | None = None


class HoldingUpdate(BaseModel):
    """编辑持仓：只改传了的字段；``buy_date`` / ``cost_price`` 传 null 表示清空。"""

    name: str | None = None
    shares: float | None = Field(default=None, gt=0)
    cost_price: float | None = Field(default=None, gt=0)
    asset_class: str | None = Field(default=None, pattern="^(stock|bond)$")
    buy_date: date | None = None
    note: str | None = None


class HoldingTradeCreate(BaseModel):
    """买入 / 卖出：自动更新持仓（买入摊薄成本、卖出结转已实现盈亏）与账户可用资金。"""

    code: str
    name: str | None = None
    side: str = Field(pattern="^(buy|sell)$")
    price: float = Field(gt=0)
    shares: float = Field(gt=0)
    fee: float | None = Field(default=None, ge=0)      # 留空按 A 股费率估算
    trade_date: date | None = None
    note: str | None = None


class HoldingAccountUpdate(BaseModel):
    """账户设置：直接改可用资金 / 银证转账（cash_delta 正数转入、负数转出）。"""

    cash: float | None = Field(default=None, ge=0)
    cash_delta: float | None = None


class PolicyUpdate(BaseModel):
    """投资政策（单行设置）：股票目标（债券 = 1 − 股票）、单票上限、上限倍数、除权提醒提前天数。"""

    stock_target: float | None = Field(default=None, gt=0, lt=1)
    single_stock_cap: float | None = Field(default=None, gt=0, le=1)
    single_stock_cap_multiple: float | None = Field(default=None, ge=1, le=10)
    ex_dividend_lookahead_days: int | None = Field(default=None, ge=1, le=60)


class ThesisUpsert(BaseModel):
    """逻辑档案（每只持仓一条）：为什么买、什么情况算逻辑破坏、目标价/估值区间、目标权重。"""

    buy_reason: str | None = None
    sell_conditions: str | None = None
    target_price: float | None = Field(default=None, gt=0)
    valuation_range: str | None = None
    target_weight: float | None = Field(default=None, gt=0, le=1)   # 占总资产比例（0.15 = 15%）


class ProposalRejectRequest(BaseModel):
    """拒绝 agent 提案（可选理由）。"""

    note: str | None = None


class AlertAckRequest(BaseModel):
    """已处理提醒：sold（已卖出）/ hold（继续持有）/ ignored（忽略），可附备注。"""

    action: str = Field(pattern="^(sold|hold|ignored)$")
    note: str | None = None
