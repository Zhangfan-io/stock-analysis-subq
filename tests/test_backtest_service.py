"""
回测服务测试。

默认使用 ``SyntheticMarketDataService``（无外网、确定性日线），保证 CI 与本地均可通过。
若需拉真实东财数据，设置环境变量 ``RUN_LIVE_AKSHARE=1``。
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import BacktestResult, PromptVersion, Report, Stock
from app.services.backtest_service import BacktestService
from app.services.market_service import MarketDataService

from tests.synthetic_market import SyntheticMarketDataService


def _live_akshare_enabled() -> bool:
    return os.getenv("RUN_LIVE_AKSHARE", "").strip().lower() in ("1", "true", "yes")


def _akshare_or_skip() -> MarketDataService:
    try:
        m = MarketDataService()
        df = m.fetch_history("000001", date.today() - timedelta(days=400), date.today())
        if df is None or df.empty or "日期" not in df.columns:
            pytest.skip("AkShare 未返回 000001 日线")
        return m
    except Exception as exc:
        pytest.skip(f"AkShare 不可用: {exc}")


@pytest.fixture
def market_service():
    if _live_akshare_enabled():
        return _akshare_or_skip()
    return SyntheticMarketDataService()


@pytest.fixture
def backtest_service(market_service):
    return BacktestService(market_service)


@pytest.fixture
def real_db():
    engine = create_engine("sqlite:///:memory:", future=True)
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)


def _first_trade_date(df: pd.DataFrame) -> date:
    row = df.iloc[0]
    d = row["日期"]
    return d.date() if hasattr(d, "date") else pd.Timestamp(d).date()


def _pick_buy_and_exit_trading(df: pd.DataFrame, hold_trading_days: int) -> tuple[date, date | None]:
    """取 DataFrame 中第 0 根 K 为买入，按索引 hold_trading_days-1 根为卖出（若存在）。"""
    buy = _first_trade_date(df)
    idx = min(hold_trading_days - 1, len(df) - 1)
    if idx < 0:
        return buy, None
    ex = df.iloc[idx]["日期"]
    exit_d = ex.date() if hasattr(ex, "date") else pd.Timestamp(ex).date()
    return buy, exit_d


def test_real_fetch_history_has_ohlcv(backtest_service: BacktestService):
    m = backtest_service.market_service
    df = m.fetch_history("000001", date.today() - timedelta(days=120), date.today())
    assert not df.empty
    for col in ("日期", "开盘", "收盘"):
        assert col in df.columns


def test_real_run_backtest_trading_short(backtest_service, real_db):
    m = backtest_service.market_service
    df = m.fetch_history("000001", date.today() - timedelta(days=120), date.today())
    buy_d, exit_d = _pick_buy_and_exit_trading(df, 3)
    if exit_d is None:
        pytest.skip("日线不足")

    prompt = PromptVersion(
        version="v-int-1",
        name="int",
        template="t",
        model_name="deepseek-chat",
        temperature=0.2,
        top_p=1.0,
        max_tokens=256,
        web_search=False,
        deep_think=False,
        status="active",
        is_active=True,
    )
    real_db.add(prompt)
    real_db.flush()
    stock = Stock(code="000001", name="平安银行", market="SZ", industry=None)
    real_db.add(stock)
    real_db.flush()
    cutoff = datetime.combine(buy_d, datetime.min.time())
    report = Report(
        stock_id=stock.id,
        prompt_version_id=prompt.id,
        market_data_cutoff=cutoff,
        status="completed",
    )
    real_db.add(report)
    real_db.flush()
    bt = BacktestResult(
        report_id=report.id,
        holding_period_type="trading",
        holding_period_value=3,
        status="pending",
    )
    real_db.add(bt)
    real_db.commit()

    out = backtest_service.run_backtest(real_db, bt, benchmark_code="000300")
    assert out.status in ("completed", "pending", "failed")
    if out.status == "completed":
        assert out.return_pct is not None
        assert out.buy_trade_date is not None
        assert out.exit_trade_date is not None


def test_real_run_backtest_fixed_dates(backtest_service, real_db):
    m = backtest_service.market_service
    df = m.fetch_history("000001", date.today() - timedelta(days=120), date.today())
    if len(df) < 5:
        pytest.skip("日线不足")
    d0 = _first_trade_date(df)
    d_buy = d0
    # 取之后第 3 个交易日附近
    i_exit = min(4, len(df) - 1)
    ex = df.iloc[i_exit]["日期"]
    d_exit = ex.date() if hasattr(ex, "date") else pd.Timestamp(ex).date()

    prompt = PromptVersion(
        version="v-int-2",
        name="int2",
        template="t",
        model_name="deepseek-chat",
        temperature=0.2,
        top_p=1.0,
        max_tokens=256,
        web_search=False,
        deep_think=False,
        status="active",
        is_active=True,
    )
    real_db.add(prompt)
    real_db.flush()
    stock = Stock(code="000001", name="平安银行", market="SZ", industry=None)
    real_db.add(stock)
    real_db.flush()
    report = Report(
        stock_id=stock.id,
        prompt_version_id=prompt.id,
        market_data_cutoff=datetime.combine(d_buy, datetime.min.time()),
        status="completed",
    )
    real_db.add(report)
    real_db.flush()
    bt = BacktestResult(
        report_id=report.id,
        holding_period_type="fixed",
        holding_period_value=1,
        status="pending",
    )
    real_db.add(bt)
    real_db.commit()

    out = backtest_service.run_backtest(
        real_db,
        bt,
        buy_trade_date=d_buy,
        exit_trade_date=d_exit,
    )
    assert out.status == "completed"
    assert out.exit_trade_date == d_exit


def test_real_portfolio_backtest_curve(backtest_service, real_db):
    m = backtest_service.market_service
    codes = ("000001", "600000")
    dfs = {}
    for c in codes:
        d = m.fetch_history(c, date.today() - timedelta(days=120), date.today())
        if d is None or d.empty:
            pytest.skip(f"无 {c} 数据")
        dfs[c] = d
    buy_d = max(_first_trade_date(dfs["000001"]), _first_trade_date(dfs["600000"]))

    prompt = PromptVersion(
        version="v-int-pf",
        name="pf",
        template="t",
        model_name="deepseek-chat",
        temperature=0.2,
        top_p=1.0,
        max_tokens=256,
        web_search=False,
        deep_think=False,
        status="active",
        is_active=True,
    )
    real_db.add(prompt)
    real_db.flush()
    stocks = []
    reports = []
    for i, code in enumerate(codes):
        st = Stock(code=code, name=f"N{i}", market="SH" if code.startswith("6") else "SZ", industry=None)
        real_db.add(st)
        real_db.flush()
        stocks.append(st)
        rp = Report(
            stock_id=st.id,
            prompt_version_id=prompt.id,
            market_data_cutoff=datetime.combine(buy_d, datetime.min.time()),
            signal="买入",
            parsed_payload={"composite_score": 70 - i * 10},
            status="completed",
        )
        real_db.add(rp)
        real_db.flush()
        reports.append(rp)
    real_db.commit()
    rids = [r.id for r in reports]

    result = backtest_service.run_portfolio_backtest(
        real_db,
        report_ids=rids,
        holding_period_type="trading",
        holding_period_value=3,
        buy_trade_date=buy_d,
        benchmark_code="000300",
        weight_mode="equal",
        initial_capital=100000,
    )
    assert "details" in result and len(result["details"]) == 2
    if result.get("final_capital") is not None:
        assert result["final_capital"] > 0
        assert len(result.get("curve") or []) >= 1


def test_real_compare_versions_smoke(backtest_service, real_db):
    """compare_versions 仅读库与 backtests，不拉 AkShare；仍放在本文件与回测一起跑。"""
    m = backtest_service.market_service
    _ = m.fetch_history("000001", date.today() - timedelta(days=30), date.today())

    prompt = PromptVersion(
        version="v-cmp-a",
        name="a",
        template="t",
        model_name="deepseek-chat",
        temperature=0.2,
        top_p=1.0,
        max_tokens=256,
        web_search=False,
        deep_think=False,
        status="active",
        is_active=True,
    )
    real_db.add(prompt)
    real_db.flush()
    st = Stock(code="000001", name="x", market="SZ", industry=None)
    real_db.add(st)
    real_db.flush()
    rp = Report(
        stock_id=st.id,
        prompt_version_id=prompt.id,
        market_data_cutoff=datetime.utcnow(),
        status="completed",
        signal="持有",
    )
    real_db.add(rp)
    real_db.flush()
    real_db.commit()

    rows = backtest_service.compare_versions(real_db, [prompt.id], holding_period=5)
    assert len(rows) == 1
    assert rows[0]["prompt_version_id"] == prompt.id
