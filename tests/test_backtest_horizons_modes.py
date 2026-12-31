"""自动回测新档位（30/60/120/250/500 交易日）与三卖出价口径（到期收盘 / 区间均价 / 区间最高）。"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import BacktestResult, PromptVersion, Report, Stock
from app.services.backtest_service import BacktestService
from app.services.market_service import MarketDataService
from app.services.prompt_stats import SCORECARD_PERIODS


class _LongMarket(MarketDataService):
    """确定性长日线（2019–2027，工作日），足够覆盖 500 交易日档位。"""

    def _frame(self, seed: int) -> pd.DataFrame:
        idx = pd.bdate_range(date(2019, 1, 1), date(2027, 12, 31))
        n = len(idx)
        base = 10.0 + (seed % 7) * 0.1
        close = [base + i * 0.01 for i in range(n)]
        open_ = [c - 0.005 for c in close]
        high = [c + 0.5 + (i % 5) * 0.05 for i, c in enumerate(close)]
        low = [c - 0.5 for c in close]
        vol = [1000 + i for i in range(n)]
        return pd.DataFrame({"日期": idx, "开盘": open_, "收盘": close, "最高": high, "最低": low, "成交量": vol})

    def fetch_history(self, stock_code: str, start: date, end: date) -> pd.DataFrame:
        return self._frame(sum(ord(c) for c in str(stock_code)))

    def fetch_history_with_source(self, stock_code: str, start: date, end: date):
        return self.fetch_history(stock_code, start, end), "合成长线"

    def fetch_benchmark_history(self, benchmark_code: str, start: date, end: date) -> pd.DataFrame:
        return self._frame(sum(ord(c) for c in f"BM:{benchmark_code}"))


@pytest.fixture
def market():
    return _LongMarket()


@pytest.fixture
def svc(market):
    return BacktestService(market)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    s = Session()
    try:
        yield s
    finally:
        s.close()


def _seed_report(db, code: str = "000001") -> Report:
    pv = PromptVersion(
        version="v-test", name="测试", template="t", model_name="m", temperature=0.1, top_p=1.0,
        max_tokens=256, web_search=False, deep_think=False, status="active", is_active=True,
    )
    db.add(pv)
    db.flush()
    st = Stock(code=code, name="测试股", market="SZ", industry=None)
    db.add(st)
    db.flush()
    cutoff = datetime(2021, 1, 4, 15, 0)
    rp = Report(
        stock_id=st.id, prompt_version_id=pv.id, market_data_cutoff=cutoff,
        status="completed", signal="买入", parsed_payload={"composite_score": 80},
    )
    db.add(rp)
    db.commit()
    return rp


def test_periods_are_sparse_up_to_two_years():
    assert BacktestService.DEFAULT_TRADING_PERIODS == (30, 60, 120, 250, 500)
    assert SCORECARD_PERIODS == (30, 60, 120, 250, 500)


def test_exit_mode_stats_close_avg_high(svc):
    hist = pd.DataFrame({
        "日期": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"]),
        "开盘": [9.8, 10.1, 11.0],
        "收盘": [10.0, 11.0, 12.0],
        "最高": [10.5, 11.5, 13.0],
    })
    stats = svc._exit_mode_stats(hist, 0, 2, 10.0)
    assert stats["close"] == (12.0, 20.0)
    assert stats["avg"] == (pytest.approx(11.0), 10.0)
    assert stats["high"] == (13.0, 30.0)
    # 窗口从 buy_pos 起算（只取第 2、3 根）
    stats2 = svc._exit_mode_stats(hist, 1, 2, 10.0)
    assert stats2["avg"][0] == pytest.approx(11.5)
    assert stats2["high"][0] == 13.0


def test_auto_backtests_create_and_complete_all_five_horizons(svc, market, db):
    rp = _seed_report(db, "000001")
    svc.ensure_default_backtests(db, rp)
    db.commit()
    pending = db.query(BacktestResult).filter_by(report_id=rp.id).all()
    assert sorted(x.holding_period_value for x in pending) == [30, 60, 120, 250, 500]
    assert all(x.status == "pending" for x in pending)

    assert svc.process_pending(db) == 5
    db.expire_all()
    rows = {x.holding_period_value: x for x in db.query(BacktestResult).filter_by(report_id=rp.id).all()}
    frame = market.fetch_history("000001", date(2019, 1, 1), date(2027, 12, 31))
    cutoff = date(2021, 1, 4)
    buy_pos = int(frame.index[frame["日期"].dt.date > cutoff][0])
    buy_px = float(frame.iloc[buy_pos]["开盘"])
    for p in (30, 60, 120, 250, 500):
        row = rows[p]
        assert row.status == "completed"
        window = frame.iloc[buy_pos:buy_pos + p]
        close_px = float(window.iloc[-1]["收盘"])
        avg_px = sum(float(v) for v in window["收盘"]) / p
        high_px = max(float(v) for v in window["最高"])
        assert row.return_pct == round((close_px / buy_px - 1) * 100, 2)
        assert row.avg_return_pct == round((avg_px / buy_px - 1) * 100, 2)
        assert row.high_return_pct == round((high_px / buy_px - 1) * 100, 2)
        assert row.exit_price == round(close_px, 4)
        assert row.avg_exit_price == round(avg_px, 4)
        assert row.high_exit_price == round(high_px, 4)
        assert row.benchmark_return_pct is not None
        # 最高（事后理论上限）≥ 到期收盘；均价介于窗口首尾之间（本数据单调上涨）
        assert row.high_return_pct >= row.return_pct >= row.avg_return_pct


def test_non_close_mode_is_not_standard_and_does_not_overwrite(svc, market, db):
    rp = _seed_report(db, "000002")
    svc.ensure_default_backtests(db, rp)
    db.commit()
    assert svc.process_pending(db) == 5
    db.expire_all()
    row = db.query(BacktestResult).filter_by(
        report_id=rp.id, holding_period_type="trading", holding_period_value=60
    ).one()
    standard_ret, standard_avg, standard_high = row.return_pct, row.avg_return_pct, row.high_return_pct

    assert svc.is_standard_run(buy_trade_date=None, exit_trade_date=None, benchmark_code="HS300")
    assert not svc.is_standard_run(buy_trade_date=None, exit_trade_date=None, benchmark_code="HS300", exit_mode="avg")
    assert not svc.is_standard_run(buy_trade_date=None, exit_trade_date=None, benchmark_code="HS300", exit_mode="high")

    res = svc.run_portfolio_backtest(
        db, report_ids=[rp.id], holding_period_type="trading", holding_period_value=60,
        benchmark_code="HS300", exit_mode="avg",
    )
    leg = res["details"][0]
    assert res["exit_mode"] == "avg"
    assert leg["backtest_id"] is None  # 临时结果，不覆盖成绩单行
    assert leg["return_pct"] == standard_avg
    assert leg["avg_return_pct"] == standard_avg and leg["high_return_pct"] == standard_high

    db.expire_all()
    row2 = db.query(BacktestResult).filter_by(id=row.id).one()
    assert (row2.return_pct, row2.avg_return_pct, row2.high_return_pct) == (standard_ret, standard_avg, standard_high)

    # 非法口径直接拒绝
    with pytest.raises(ValueError, match="exit_mode"):
        svc.run_portfolio_backtest(db, report_ids=[rp.id], holding_period_value=30, exit_mode="weird")
