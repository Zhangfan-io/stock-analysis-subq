"""行情拉取与 AkShare 网络层。

AkShare 接口契约（与 ``app.services.stock_think_info_fetcher`` 模块 docstring 一致；请勿随意替换）：

- ``ak.stock_value_em(symbol)``：个股日频估值/收盘价；**symbol 须为 6 位** A 股代码；与下游
  ``standardize_zh_a_daily_df`` / 日期列解析耦合。
- ``ak.index_zh_a_hist(symbol, period, start_date, end_date)``：A 股指数日线；日期 ``%Y%m%d``；
  用于基准（如沪深300），勿与个股接口混用。
- ``ak.stock_individual_info_em(symbol)``：个股资料；**symbol 6 位**；结果经 ``akshare_stock_individual_info_em_df_to_dict``。

**给维护者与 AI**：改函数名、参数名或代码形态前必须对照当前 akshare 版本并跑 ``scripts/test_akshare.py``；
勿在 ``stock_value_em`` / ``index_zh_a_hist`` / ``stock_cyq_em`` 等未声明处添加 ``timeout``。
"""

from __future__ import annotations

import contextlib
import logging
import os
import random
import threading
import time
from datetime import date, datetime, timedelta
from importlib import import_module

import pandas as pd
from tenacity import retry, stop_after_attempt, wait_exponential

from app.utils import (
    akshare_stock_individual_info_em_df_to_dict,
    build_market_context_dict,
    dataframe_column_ci,
    normalize_zh_a_stock_code_6digit,
    standardize_zh_a_daily_df,
)

logger = logging.getLogger(__name__)

# 所有经 _no_proxy 的 AkShare 请求在同进程内串行（RLock），且任意两次 HTTP 调用之间
# 间隔约 AKSHARE_ACCESS_GAP_MIN～MAX 秒（默认 0.8～1.2s），与调用方实例数无关。
_akshare_net_lock = threading.RLock()
_akshare_last_release_monotonic: float = 0.0


def _akshare_enforce_idle_gap() -> None:
    """在已持有 _akshare_net_lock 的前提下：距上一次 AkShare 请求结束至少间隔随机 gap 秒。"""
    global _akshare_last_release_monotonic
    gap_lo = float(os.getenv("AKSHARE_ACCESS_GAP_MIN", "0.8"))
    gap_hi = float(os.getenv("AKSHARE_ACCESS_GAP_MAX", "1.2"))
    if gap_hi < gap_lo:
        gap_lo, gap_hi = gap_hi, gap_lo
    gap = random.uniform(gap_lo, gap_hi)
    now = time.monotonic()
    if _akshare_last_release_monotonic > 0:
        wait = _akshare_last_release_monotonic + gap - now
        if wait > 0:
            time.sleep(wait)


def _akshare_mark_request_finished() -> None:
    global _akshare_last_release_monotonic
    _akshare_last_release_monotonic = time.monotonic()


@contextlib.contextmanager
def _no_proxy():
    """临时清除代理环境变量并关闭 SSL 校验；RLock 串行化全进程 AkShare HTTP，并强制请求间隔。"""
    with _akshare_net_lock:
        _akshare_enforce_idle_gap()
        proxy_keys = ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"]
        saved = {k: os.environ.pop(k, None) for k in proxy_keys}
        no_proxy_saved = os.environ.pop("NO_PROXY", None)
        os.environ["NO_PROXY"] = "*"
        import requests as _req
        import urllib3

        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        _orig_send = _req.Session.send

        def _send_no_ssl(self, request, **kwargs):  # type: ignore[override]
            kwargs["verify"] = False
            return _orig_send(self, request, **kwargs)

        _req.Session.send = _send_no_ssl  # type: ignore[method-assign]
        try:
            yield
        finally:
            _req.Session.send = _orig_send  # type: ignore[method-assign]
            os.environ.pop("NO_PROXY", None)
            if no_proxy_saved is not None:
                os.environ["NO_PROXY"] = no_proxy_saved
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v
            _akshare_mark_request_finished()


class MarketDataService:
    BENCHMARK_ALIASES = {
        "HS300": "000300",
        "CSI300": "000300",
        "沪深300": "000300",
        "SH000300": "000300",
        "SZ399300": "399300",
    }

    def _get_akshare(self):
        try:
            return import_module("akshare")
        except Exception as exc:
            raise RuntimeError("akshare unavailable") from exc

    def _normalize_benchmark_code(self, benchmark_code: str) -> str:
        code = str(benchmark_code or "").strip().upper()
        if not code:
            return code
        return self.BENCHMARK_ALIASES.get(code, code)

    def build_market_context(
        self,
        stock_code: str,
        stock_name: str,
        cutoff: datetime,
        *,
        daily: pd.DataFrame,
        basic_info: dict | None = None,
    ) -> dict:
        """由**已拉取**的 AkShare 日线生成结构化行情（不经额外网络请求）。实现见 ``utils.build_market_context_dict``。"""
        return build_market_context_dict(
            stock_code, stock_name, cutoff, daily=daily, basic_info=basic_info
        )

    @retry(
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, min=2, max=22),
        reraise=True,
    )
    def fetch_history(self, stock_code: str, start: date, end: date) -> pd.DataFrame:
        ak = self._get_akshare()
        try:
            norm = normalize_zh_a_stock_code_6digit(stock_code)
        except ValueError:
            return pd.DataFrame(columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])
        with _no_proxy():
            # AkShare: stock_value_em — 契约见本模块顶部；symbol=6 位 norm。
            raw = ak.stock_value_em(symbol=norm)
        if raw is None or raw.empty:
            return pd.DataFrame(columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])
        date_c = dataframe_column_ci(raw, "数据日期", "日期", "trade_date")
        if date_c is None:
            return pd.DataFrame(columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])
        f = raw.copy()
        f["_dt"] = pd.to_datetime(f[date_c], errors="coerce")
        lo, hi = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
        f = f[(f["_dt"].dt.normalize() >= lo) & (f["_dt"].dt.normalize() <= hi)].drop(columns=["_dt"], errors="ignore")
        if f.empty:
            return pd.DataFrame(columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])
        frame = standardize_zh_a_daily_df(f)
        if frame.empty:
            return pd.DataFrame(columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])
        frame = frame.sort_values("日期").reset_index(drop=True)
        start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
        lo, hi = start_ts.normalize(), end_ts.normalize()
        frame = frame[(frame["日期"].dt.normalize() >= lo) & (frame["日期"].dt.normalize() <= hi)].reset_index(drop=True)
        return frame

    def fetch_benchmark_history(self, benchmark_code: str, start: date, end: date) -> pd.DataFrame:
        code = self._normalize_benchmark_code(benchmark_code)
        if not code:
            return pd.DataFrame(columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])

        ak = self._get_akshare()

        # 优先走指数接口，避免把指数代码当股票代码导致无数据。
        try:
            with _no_proxy():
                # AkShare: index_zh_a_hist — 指数日线专用；period/start_date/end_date 勿改格式。
                index_frame = ak.index_zh_a_hist(
                    symbol=code,
                    period="daily",
                    start_date=start.strftime("%Y%m%d"),
                    end_date=end.strftime("%Y%m%d"),
                )
            if index_frame is not None and not index_frame.empty:
                index_frame = index_frame.copy()
                index_frame["日期"] = pd.to_datetime(index_frame["日期"])
                return index_frame.sort_values("日期").reset_index(drop=True)
        except Exception:
            pass

        for candidate in [code, code[-6:] if len(code) > 6 else code]:
            try:
                return self.fetch_history(candidate, start, end)
            except Exception:
                continue

        return pd.DataFrame(columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])

    @retry(
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, min=2, max=22),
        reraise=True,
    )
    def fetch_basic_info(self, stock_code: str) -> dict:
        ak = self._get_akshare()
        try:
            norm = normalize_zh_a_stock_code_6digit(stock_code)
        except ValueError:
            return {}
        try:
            with _no_proxy():
                # AkShare: stock_individual_info_em — 契约见本模块顶部；与 fetcher 共用解析逻辑。
                frame = ak.stock_individual_info_em(symbol=norm)
        except Exception:
            return {}
        return akshare_stock_individual_info_em_df_to_dict(frame)
