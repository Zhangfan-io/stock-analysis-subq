from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator


class PromptVersionCreate(BaseModel):
    version: str
    name: str
    template: str
    model_name: str
    temperature: float = Field(default=0.2, ge=0, le=2)
    top_p: float = Field(default=1.0, ge=0, le=1)
    max_tokens: int = Field(default=4096)
    web_search: bool = True
    deep_think: bool = True
    status: str = "draft"
    is_active: bool = False


class PromptVersionOut(PromptVersionCreate):
    id: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class StockImportText(BaseModel):
    content: str
    list_name: str | None = None
    description: str | None = None
    list_id: int | None = None
    append_to_list: bool = False


class StockOut(BaseModel):
    id: int
    code: str
    name: str
    market: str | None = None
    industry: str | None = None

    class Config:
        from_attributes = True


class StockListCreate(BaseModel):
    name: str
    description: str | None = None
    stock_ids: list[int] = []
    source: str = "manual"


class StockListOut(BaseModel):
    id: int
    name: str
    description: str | None = None
    source: str
    created_at: datetime
    updated_at: datetime
    stocks: list[StockOut]


class SingleAnalyzeRequest(BaseModel):
    prompt_version_id: int
    stock_id: int
    analysis_cutoff: datetime | None = None


class BatchAnalyzeRequest(BaseModel):
    prompt_version_id: int
    stock_ids: list[int] = Field(min_length=1)
    analysis_cutoff: datetime | None = None

    @field_validator("stock_ids")
    @classmethod
    def validate_batch_stock_limit(cls, v: list[int]) -> list[int]:
        from app.config import get_settings

        max_n = get_settings().max_batch_analyze_stocks
        if max_n is not None and len(v) > max_n:
            raise ValueError(f"批量分析最多允许 {max_n} 只股票（AI token 成本控制）")
        return v


class ReportOut(BaseModel):
    id: int
    stock_id: int
    stock_code: str
    stock_name: str
    prompt_version_id: int
    prompt_version: str
    status: str
    signal: str | None
    confidence: float | None
    raw_report: str | None
    error_message: str | None
    generated_at: datetime
    market_data_cutoff: datetime
    buy_trade_date: date | None
    buy_price: float | None
    backtests: list[dict]


class BatchJobOut(BaseModel):
    id: int
    prompt_version_id: int
    prompt_version: str
    status: str
    total_count: int
    completed_count: int
    success_count: int
    failed_count: int
    stop_requested: bool
    current_stock_code: str | None
    analysis_cutoff: datetime | None
    created_at: datetime
    updated_at: datetime


class FilterListRequest(BaseModel):
    name: str
    signal: str | None = None
    min_confidence: float | None = Field(default=None, ge=0, le=1)
    min_score: float | None = None
    prompt_version_id: int | None = None
    result_filename: str | None = None


class ManualBacktestRequest(BaseModel):
    report_id: int
    holding_period_type: str = Field(pattern="^(trading|workday|fixed|calendar)$")
    holding_period_value: int = Field(ge=1, le=365)
    buy_trade_date: date | None = None
    exit_trade_date: date | None = None
    benchmark_code: str | None = None


class CompareSummaryRow(BaseModel):
    prompt_version_id: int
    prompt_version: str
    holding_period: int
    avg_return_pct: float | None
    win_rate: float | None
    report_total: int
    report_completed: int
    details: list[dict]
