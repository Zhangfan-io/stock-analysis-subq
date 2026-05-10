"""
行情 info：日线（东财 ``stock_value_em`` 日频收盘价与估值列）+ 结构化摘要（snapshot / windows / samples）、财务与估值、十大股东、筹码。
不含 RSI、MACD、布林带等短线交易指标；侧重中长期收益、波动、回撤、均线位置与流动性。
请求包在 _no_proxy 内；全进程 AkShare HTTP 经 ``market_service._no_proxy`` 串行，
间隔约 0.8~1.2 秒/次（环境变量 ``AKSHARE_ACCESS_GAP_MIN`` / ``AKSHARE_ACCESS_GAP_MAX`` 可调）。
十大股东：TOP10_SHAREHOLDER_DATE（默认自动计算最近一个可用季度末）。

调试版：所有进度和错误均写入 stock_fetcher_debug.log 文件。

``collect_raw_and_processed_text`` 返回 ``(processed_text, raw_text, sidecar)``，其中 ``sidecar`` 为
``{"daily": DataFrame, "basic_info": dict}``，供分析服务生成 ``build_market_context_dict``（无额外网络）。
未传 ``cached_daily`` 时若提供 ``ref_end``，日线请求区间为 ``ref_end-365d``～``ref_end`` 并截断至该日。

--------------------------------------------------------------------
AkShare 接口契约（与 ``app.services.market_service`` 同源约定）
--------------------------------------------------------------------
本文件经 ``_call_ak_with_retry`` 调用的接口及**当前**约定如下（可选块可传 ``_quick_fail=True``：最多 2 次、短退避）；升级 akshare 或改逻辑前请先对照
官方文档 / 源码签名，并跑 ``scripts/test_akshare.py`` 做冒烟。

- ``ak.stock_value_em(symbol)``：东财个股日频估值表（含收盘价、市值、PE 等）。**symbol 用 6 位**
  A 股代码（与 ``normalize_zh_a_stock_code_6digit`` 一致），**不接受** ``timeout``；下游依赖
  ``数据日期``/``日期``/``trade_date`` 等列名（见 ``dataframe_column_ci``）。勿擅自换数据源或改 code 形态。
- ``ak.stock_individual_info_em(symbol, timeout=...)``：东财个股资料；**symbol 6 位**；**仅该接口**
  在 akshare 中带 ``timeout``，其余接口勿传（由 ``_kwargs_for_ak_call`` 按签名剥离）。
- ``ak.stock_financial_analysis_indicator(symbol, start_year)``：财务分析指标；**symbol 6 位**。
- ``ak.stock_gdfx_top_10_em(symbol, date)``：十大股东；**symbol** 优先 ``sh/sz`` + 6 位，失败再试 6 位；
  **date** 为报告期 ``YYYYMMDD``（见 ``_resolve_top10_shareholder_date``）。
- ``ak.stock_cyq_em(symbol, adjust)``：筹码分布；**symbol 6 位**；``adjust`` 与项目内统一为 ``qfq``。

指数日线 ``ak.index_zh_a_hist`` 仅用于 ``app.services.market_service`` 基准行情，**本文件不调用**。

**给维护者与 AI 助手**：请勿在未通读上述契约与测试的情况下替换 akshare 函数名、增删 keyword、
把 ``timeout`` 传给未声明该参数的接口，或把 ``stock_value_em`` 换成其它日线源（会破坏列名与
``standardize_zh_a_daily_df`` 的假设）。若必须修改，请同步更新本段、相关工具函数与测试。
--------------------------------------------------------------------
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import random
import re
import sys
import time
import traceback
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

import akshare as ak
import numpy as np
import pandas as pd
import requests

from app.services.market_service import _no_proxy
from app.utils import (
    akshare_stock_individual_info_em_df_to_dict,
    dataframe_column_ci,
    normalize_zh_a_stock_code_6digit,
    standardize_zh_a_daily_df,
)

# 与历史测试/文档中的命名一致
_normalize_a_share_code = normalize_zh_a_stock_code_6digit

# 配置调试日志：写入文件 stock_fetcher_debug.log，同时可在控制台看到（可关闭）
DEBUG_LOG_FILE = "stock_fetcher_debug.log"
debug_logger = logging.getLogger("StockFetcher")
debug_logger.setLevel(logging.DEBUG)
if not debug_logger.handlers:
    fh = logging.FileHandler(DEBUG_LOG_FILE, encoding='utf-8')
    fh.setLevel(logging.DEBUG)
    formatter = logging.Formatter("[%(asctime)s] %(levelname)s %(message)s")
    fh.setFormatter(formatter)
    debug_logger.addHandler(fh)
    # 如果你希望同时看到控制台输出，取消下面注释
    # ch = logging.StreamHandler()
    # ch.setLevel(logging.DEBUG)
    # ch.setFormatter(formatter)
    # debug_logger.addHandler(ch)


def _latest_report_date() -> str:
    today = datetime.now().date()
    candidates = [date(today.year, 3, 31), date(today.year, 6, 30),
                  date(today.year, 9, 30), date(today.year, 12, 31)]
    past = [d for d in candidates if d <= today]
    return max(past).strftime("%Y%m%d") if past else date(today.year - 1, 12, 31).strftime("%Y%m%d")


def _resolve_top10_shareholder_date() -> str:
    env_val = os.getenv("TOP10_SHAREHOLDER_DATE", "").strip()
    return env_val if env_val and re.fullmatch(r"\d{8}", env_val) else _latest_report_date()


def _kwargs_for_ak_call(func: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    """AkShare 各接口参数不一致（例如仅 ``stock_individual_info_em`` 支持 ``timeout``），只传入目标函数接受的 keyword。

    勿删除本函数或改回「无脑 **kwargs」转发：否则会在未支持 ``timeout`` 的接口上触发 TypeError。
    """
    try:
        sig = inspect.signature(func)
    except (TypeError, ValueError):
        return dict(kwargs)
    params = sig.parameters.values()
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
        return dict(kwargs)
    allowed = {
        name
        for name, p in sig.parameters.items()
        if p.kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return {k: v for k, v in kwargs.items() if k in allowed}


def _safe_float(v: Any, ndigits: int = 4) -> Optional[float]:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    try:
        return round(float(v), ndigits)
    except (TypeError, ValueError):
        return None


def _safe_int(v: Any) -> Optional[int]:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


class StockThinkInfoFetcher:
    def __init__(self, base_dir: str | None = None) -> None:
        self.base_dir = base_dir
        self.max_retries = 5
        debug_logger.info("StockThinkInfoFetcher 实例化")

    def format_symbol(self, sym: str) -> str:
        code = normalize_zh_a_stock_code_6digit(sym)
        return "sh" + code if code.startswith("6") else "sz" + code

    # ---------- 通用重试（日志记录）；所有本类内 AkShare HTTP 均经此入口 + _kwargs_for_ak_call ----------
    def _call_ak_with_retry(
        self,
        func: Callable[..., pd.DataFrame],
        *args,
        _arg_name: str = "",
        _quick_fail: bool = False,
        **kwargs,
    ) -> pd.DataFrame:
        call_kwargs = _kwargs_for_ak_call(func, kwargs)
        if call_kwargs != kwargs:
            debug_logger.debug(
                f"请求 [{_arg_name}] 已按签名过滤 kwargs: 调用 {call_kwargs!r}（原始含 {set(kwargs) - set(call_kwargs)}）"
            )
        cap = 2 if _quick_fail else self.max_retries
        debug_logger.info(
            f"请求 [{_arg_name}] 开始，args={args}, kwargs={kwargs}，"
            f"最多 {cap} 次{'（快速失败）' if _quick_fail else ''}"
        )
        last_exc = None
        for attempt in range(1, cap + 1):
            start = time.time()
            try:
                with _no_proxy():
                    debug_logger.debug(f"  尝试 {attempt}/{cap} ...")
                    result = func(*args, **call_kwargs)
                elapsed = time.time() - start
                if isinstance(result, pd.DataFrame):
                    if result.empty:
                        debug_logger.warning(f"  尝试 {attempt} 返回空 DataFrame，耗时 {elapsed:.2f}s")
                        if attempt < cap:
                            self._backoff(attempt, quick=_quick_fail)
                            continue
                        return pd.DataFrame()
                    debug_logger.info(f"  尝试 {attempt} 成功，形状 {result.shape}，耗时 {elapsed:.2f}s")
                    return result
                else:
                    debug_logger.warning(f"  尝试 {attempt} 未返回 DataFrame，类型 {type(result)}")
                    return pd.DataFrame()
            except (requests.exceptions.RequestException, ConnectionError, OSError) as e:
                last_exc = e
                elapsed = time.time() - start
                debug_logger.error(f"  尝试 {attempt} 网络错误，耗时 {elapsed:.2f}s: {e}\n{traceback.format_exc()}")
                if attempt < cap:
                    self._backoff(attempt, quick=_quick_fail)
                else:
                    debug_logger.error(f"  {_arg_name} 重试耗尽，最后错误: {last_exc}")
            except Exception as e:
                last_exc = e
                elapsed = time.time() - start
                debug_logger.error(f"  尝试 {attempt} 其他异常，耗时 {elapsed:.2f}s: {e}\n{traceback.format_exc()}")
                if attempt < cap:
                    self._backoff(attempt, quick=_quick_fail)
                else:
                    debug_logger.error(f"  {_arg_name} 重试耗尽，最后错误: {last_exc}")
        return pd.DataFrame()

    def _backoff(self, attempt: int, quick: bool = False) -> None:
        if quick:
            wait = random.uniform(0.25, 0.75)
            debug_logger.debug(f"退避等待(快速) {wait:.2f}s")
            time.sleep(wait)
            return
        base = 2 ** attempt
        jitter = random.uniform(0, base * 0.5)
        wait = base + jitter
        debug_logger.debug(f"退避等待 {wait:.1f}s")
        time.sleep(wait)

    # ---------- 日线标准化 ----------
    def _normalize_daily(self, df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            debug_logger.warning("_normalize_daily 收到空数据")
            return pd.DataFrame()
        debug_logger.info(f"开始标准化日线数据，原始形状 {df.shape}")
        d = standardize_zh_a_daily_df(df)
        if "日期" not in d.columns:
            if d.index.name and str(d.index.name).strip():
                d = d.reset_index().rename(columns={d.index.name: "日期"})
            else:
                debug_logger.error("标准化后仍缺少'日期'列")
                return pd.DataFrame()
        d = d.copy()
        d["日期"] = pd.to_datetime(d["日期"], errors="coerce")
        for col in ("开盘", "收盘", "最高", "最低", "成交量", "成交额"):
            if col in d.columns:
                d[col] = pd.to_numeric(d[col], errors="coerce")
        if "成交量" not in d.columns:
            d["成交量"] = 0.0
        d = d.dropna(subset=["日期", "收盘"]).sort_values("日期")
        d = d.drop_duplicates(subset=["日期"], keep="last").reset_index(drop=True)
        d["成交量"] = d["成交量"].fillna(0.0)
        debug_logger.info(f"日线标准化完成，最终形状 {d.shape}")
        return d

    def compute_features(self, df: pd.DataFrame) -> pd.DataFrame:
        d = self._normalize_daily(df)
        if d.empty:
            return d
        close = d["收盘"].astype(float)
        vol = d["成交量"].astype(float)
        for w in (20, 60, 120):
            d[f"MA{w}"] = close.rolling(w, min_periods=max(5, w // 3)).mean()
        d["MA180"] = close.rolling(180, min_periods=1).mean()
        rets = close.pct_change()
        d["volatility_60d_annualized"] = rets.rolling(60, min_periods=20).std() * np.sqrt(252)
        d["drawdown_from_peak"] = close / close.cummax().replace(0, np.nan) - 1.0
        d["avg_volume_60d"] = vol.rolling(60, min_periods=20).mean()
        if "成交额" in d.columns:
            d["typical_daily_amount_60d"] = d["成交额"].rolling(60, min_periods=20).mean()
        else:
            d["typical_daily_amount_60d"] = (close * vol).rolling(60, min_periods=20).mean()
        debug_logger.info("特征计算完成")
        return d

    def _chip_latest_dict(self, df: pd.DataFrame) -> dict:
        if df is None or df.empty:
            return {}
        d = df.copy()
        date_col = next((c for c in ("日期", "date", "交易日期", "报告期") if c in d.columns), None)
        if date_col:
            d[date_col] = pd.to_datetime(d[date_col], errors="coerce").dt.strftime("%Y-%m-%d")
        return d.iloc[-1].to_dict()

    def _financial_summary(self, df: pd.DataFrame, periods: int = 10) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame()
        d = df.copy()
        date_col = next((c for c in ("日期", "date", "报告期", "report_date") if c in d.columns), None)
        if date_col is None:
            return pd.DataFrame()
        if date_col != "日期":
            d = d.rename(columns={date_col: "日期"})
        d["日期"] = pd.to_datetime(d["日期"], errors="coerce")
        d = d.dropna(subset=["日期"]).sort_values("日期", ascending=False)
        d = d.drop_duplicates(subset=["日期"], keep="first").head(periods)
        keep = ["日期", "净资产收益率(%)", "销售毛利率(%)", "销售净利率(%)",
                "资产负债率(%)", "流动比率", "速动比率",
                "摊薄每股收益(元)", "每股净资产_调整后(元)",
                "主营业务收入增长率(%)", "净利润增长率(%)",
                "经营现金净流量对销售收入比率(%)", "经营现金净流量与净利润的比率(%)"]
        cols = [f for f in keep if f in d.columns]
        return d[cols] if cols else pd.DataFrame()

    def _section(self, title: str, content: Any, lines: list[str]) -> None:
        lines.append(f"# {title}")
        if isinstance(content, (dict, list)):
            lines.append(json.dumps(content, ensure_ascii=False, indent=2, default=str))
        elif isinstance(content, pd.DataFrame):
            lines.append(content.to_string(index=False, max_rows=30))
        else:
            lines.append(str(content))
        lines.append("")

    def _build_market_structured(self, df: pd.DataFrame, tech: pd.DataFrame) -> dict:
        if df.empty or tech.empty:
            raise RuntimeError("行情数据为空")
        recent = tech.tail(180).dropna(subset=["日期", "收盘"])
        if len(recent) < 20:
            raise RuntimeError(f"可用交易日仅 {len(recent)} 天")
        recent = recent.sort_values("日期").reset_index(drop=True)
        last_row = recent.iloc[-1]
        last_close = float(last_row["收盘"])

        dd_max = float((recent["收盘"] / recent["收盘"].cummax() - 1.0).min()) if not recent.empty else None
        ma60 = last_row.get("MA60")
        ma120 = last_row.get("MA120")
        ma180 = last_row.get("MA180")
        vol_ann = _safe_float(last_row.get("volatility_60d_annualized"))

        def _pct_ma(v):
            return round((last_close / float(v) - 1.0) * 100, 2) if pd.notna(v) and float(v) != 0 else None

        snapshot = {
            "date": recent["日期"].iat[-1].strftime("%Y-%m-%d"),
            "last_price": round(last_close, 4),
            "available_days": len(recent),
            "high_180d": round(float(recent["最高"].max()), 4) if "最高" in recent else None,
            "low_180d": round(float(recent["最低"].min()), 4) if "最低" in recent else None,
            "volatility_60d_ann": vol_ann,
            "drawdown_max_180d": round(dd_max, 4) if dd_max is not None else None,
            "ma60": _safe_float(ma60),
            "ma120": _safe_float(ma120),
            "ma180": _safe_float(ma180),
            "pct_vs_ma60": _pct_ma(ma60),
            "pct_vs_ma120": _pct_ma(ma120),
            "pct_vs_ma180": _pct_ma(ma180),
            "avg_volume_60d": _safe_int(last_row.get("avg_volume_60d")),
            "avg_amount_60d": _safe_float(last_row.get("typical_daily_amount_60d"), 2),
        }

        windows = []
        for w, ma_col in [(20, "MA20"), (60, "MA60"), (120, "MA120"), (180, "MA180")]:
            seg = tech.tail(w).dropna(subset=["收盘"])
            if len(seg) < 2:
                continue
            c0, c1 = float(seg["收盘"].iat[0]), float(seg["收盘"].iat[-1])
            ret = round((c1 / c0 - 1.0) * 100, 2) if c0 != 0 else None
            vol = float(seg["收盘"].pct_change().std() * np.sqrt(252)) if len(seg) > 4 else None
            dd = float((seg["收盘"] / seg["收盘"].cummax() - 1.0).min())
            avg_vol = _safe_int(seg["成交量"].mean()) if "成交量" in seg else None
            avg_amt = _safe_float(seg["成交额"].mean()) if "成交额" in seg else _safe_float((seg["收盘"] * seg["成交量"]).mean())
            ma_val = seg[ma_col].iat[-1] if ma_col in seg.columns else np.nan
            windows.append({
                "window": w,
                "return_pct": ret,
                "ann_volatility": round(vol, 4) if vol else None,
                "max_drawdown": round(dd, 4),
                "avg_volume": avg_vol,
                "avg_amount": avg_amt,
                "close_vs_ma_pct": _pct_ma(ma_val),
            })

        samples = []
        if "最高" in recent and "最低" in recent:
            hi = recent.loc[recent["最高"].idxmax()]
            lo = recent.loc[recent["最低"].idxmin()]
            for row in (hi, lo):
                samples.append({
                    "date": row["日期"].strftime("%Y-%m-%d"),
                    "open": _safe_float(row.get("开盘")),
                    "close": _safe_float(row.get("收盘")),
                    "high": _safe_float(row.get("最高")),
                    "low": _safe_float(row.get("最低")),
                    "volume": _safe_int(row.get("成交量")),
                })
        if len(recent) > 4:
            idxs = np.linspace(0, len(recent) - 1, 8, dtype=int)[1:-1]
            for i in idxs:
                row = recent.iloc[int(i)]
                samples.append({
                    "date": row["日期"].strftime("%Y-%m-%d"),
                    "open": _safe_float(row.get("开盘")),
                    "close": _safe_float(row.get("收盘")),
                    "high": _safe_float(row.get("最高")),
                    "low": _safe_float(row.get("最低")),
                    "volume": _safe_int(row.get("成交量")),
                })

        return {"snapshot": snapshot, "windows": windows, "samples": samples}

    # ---------- 核心收集方法 ----------
    def collect_raw_and_processed_text(
        self,
        symbol: str,
        cname: str,
        ref_end: datetime | None = None,
        *,
        cached_daily: pd.DataFrame | None = None,
        prefetched_individual_info: dict | None = None,
    ) -> tuple[str, str, dict]:
        code = normalize_zh_a_stock_code_6digit(symbol)
        debug_logger.info(f"========== 开始分析股票 {code} ({cname}) ==========")
        raw, out = [], []
        warnings = []

        # ---------- 日线（东财日频估值表：含收盘价与市值/PE 等；与下方估值共用一次请求）----------
        # AkShare: ak.stock_value_em — 见模块 docstring「AkShare 接口契约」。勿换日线源、勿改 symbol 为带 sh/sz。
        val_full: pd.DataFrame | None = None
        if cached_daily is not None and not cached_daily.empty:
            debug_logger.info("使用缓存的日线数据")
            df = self._normalize_daily(cached_daily)
        else:
            if ref_end is not None:
                end_d = ref_end.date()
                start_d = end_d - timedelta(days=365)
            else:
                end_d = datetime.now().date()
                start_d = end_d - timedelta(days=360)
            val_full = self._call_ak_with_retry(
                ak.stock_value_em,
                symbol=code,
                _arg_name="日频估值/收盘价",
            )
            if val_full is None or val_full.empty:
                raise RuntimeError(f"日线数据为空，code={code}")
            date_c = dataframe_column_ci(val_full, "数据日期", "日期", "trade_date")
            if date_c is None:
                raise RuntimeError(f"日线数据无日期列，code={code}")
            slice_df = val_full.copy()
            slice_df["_dt"] = pd.to_datetime(slice_df[date_c], errors="coerce")
            lo, hi = pd.Timestamp(start_d).normalize(), pd.Timestamp(end_d).normalize()
            slice_df = slice_df[(slice_df["_dt"].dt.normalize() >= lo) & (slice_df["_dt"].dt.normalize() <= hi)]
            slice_df = slice_df.drop(columns=["_dt"], errors="ignore")
            if slice_df.empty:
                raise RuntimeError(f"日线数据在区间内为空，code={code}")
            df = self._normalize_daily(slice_df)

        if ref_end is not None and not df.empty and "日期" in df.columns:
            cd = pd.Timestamp(ref_end.date()).normalize()
            df = df[df["日期"].dt.normalize() <= cd].dropna(subset=["日期"]).reset_index(drop=True)

        if df.empty:
            raise RuntimeError(f"日线数据为空，code={code}")
        if (
            len(df) >= 60
            and (df["成交量"].tail(60) == 0).all()
            and float(df["成交量"].max()) > 0
        ):
            raise RuntimeError(f"股票 {code} 近60日无成交，疑似停牌")

        daily_for_market_ctx = df.copy()

        tech = self.compute_features(df)
        market = self._build_market_structured(df, tech)
        self._section("行情结构化摘要", market, out)

        # ---------- 估值（与日线同源时复用 val_full，避免重复请求）----------
        # AkShare: ak.stock_value_em（同上）。勿在未命中缓存时改用其它估值接口，以免列名不一致。
        if val_full is not None and not val_full.empty:
            val_df = val_full
        else:
            val_df = self._call_ak_with_retry(
                ak.stock_value_em,
                symbol=code,
                _arg_name="估值数据",
            )
        if not val_df.empty:
            self._section("估值原始数据", val_df, raw)
        val_info = {}
        if not val_df.empty:
            last = val_df.iloc[-1]
            for k in ["总市值", "流通市值", "市盈率-动态", "市盈率-TTM", "市净率",
                      "股息率", "营业收入", "净利润"]:
                if k in val_df.columns and pd.notna(last[k]):
                    val_info[k] = _safe_float(last[k])
            if "市盈率-TTM" not in val_info and "PE(TTM)" in val_df.columns and pd.notna(last.get("PE(TTM)")):
                val_info["市盈率-TTM"] = _safe_float(last["PE(TTM)"])
            if "市盈率-动态" not in val_info and "PE(动)" in val_df.columns and pd.notna(last.get("PE(动)")):
                val_info["市盈率-动态"] = _safe_float(last["PE(动)"])
            elif "市盈率-动态" not in val_info and "PE(静)" in val_df.columns and pd.notna(last.get("PE(静)")):
                val_info["市盈率-动态"] = _safe_float(last["PE(静)"])

        # ---------- 个股信息 ----------
        # AkShare: ak.stock_individual_info_em — 唯一可传 timeout 的接口；输出经 akshare_stock_individual_info_em_df_to_dict。
        info = {}
        if prefetched_individual_info:
            info = {str(k).strip(): v for k, v in prefetched_individual_info.items()
                    if str(k).strip() and v is not None}
        else:
            raw_info_df = self._call_ak_with_retry(
                ak.stock_individual_info_em,
                symbol=code,
                timeout=10,
                _arg_name="个股信息",
                _quick_fail=True,
            )
            if not raw_info_df.empty:
                tmp = akshare_stock_individual_info_em_df_to_dict(raw_info_df)
                if tmp:
                    keep = ["股票代码", "股票简称", "总市值", "流通市值", "行业", "上市时间",
                            "总股本", "流通股", "市盈率-动态", "市盈率-TTM", "市净率"]
                    info = {k: tmp[k] for k in keep if k in tmp}

        if not info or not all(k in info for k in ["总市值", "市盈率-动态", "市净率"]):
            info.setdefault("股票代码", code)
            info.setdefault("股票简称", cname)
            for k in ["总市值", "流通市值", "市盈率-动态", "市盈率-TTM", "市净率"]:
                if (k not in info or info.get(k) is None) and k in val_info:
                    info[k] = val_info[k]
            if "数据来源" not in info:
                info["数据来源"] = "估值表兜底" if any(k in val_info for k in ["总市值", "市盈率-动态"]) else "未知"

        if not info:
            raise RuntimeError(f"无法获取个股信息，code={code}")

        self._section("个股信息", info, raw)
        self._section("个股信息", info, out)
        if val_info:
            self._section("估值关键指标", val_info, out)
            self._section("估值关键指标", val_info, raw)

        # ---------- 财务 ----------
        # AkShare: ak.stock_financial_analysis_indicator — 勿传 timeout；勿删 start_year 与下游摘要逻辑的对应关系。
        analysis_df = self._call_ak_with_retry(
            ak.stock_financial_analysis_indicator,
            symbol=code,
            start_year="2020",
            _arg_name="财务分析指标",
            _quick_fail=True,
        )
        if not analysis_df.empty:
            self._section("财务分析指标", analysis_df, raw)
            self._section("财务分析指标", analysis_df, out)
            summary = self._financial_summary(analysis_df)
            if not summary.empty:
                self._section("财务指标摘要", summary, out)

        # ---------- 十大股东 ----------
        # AkShare: ak.stock_gdfx_top_10_em — symbol 先试 sh/sz+6 位再试 6 位；date=报告期 YYYYMMDD。勿合并为单次错误格式。
        top10_date = _resolve_top10_shareholder_date()
        debug_logger.info(f"十大股东日期: {top10_date}")
        top10_list = []
        for sym in (self.format_symbol(code), code):
            t_df = self._call_ak_with_retry(
                ak.stock_gdfx_top_10_em,
                symbol=sym,
                date=top10_date,
                _arg_name="十大股东",
                _quick_fail=True,
            )
            if not t_df.empty:
                top10_list = t_df.to_dict(orient="records")
                break
        self._section("十大股东明细", top10_list, raw)
        self._section("十大股东明细", top10_list, out)

        # ---------- 筹码 ----------
        # AkShare: ak.stock_cyq_em — symbol 6 位；adjust 与全项目统一为 qfq。勿向此接口传 timeout。
        chip_df = self._call_ak_with_retry(
            ak.stock_cyq_em,
            symbol=code,
            adjust="qfq",
            _arg_name="筹码分布",
            _quick_fail=True,
        )
        if not chip_df.empty:
            self._section("筹码分布原始数据", chip_df, raw)
            self._section("筹码分布最新摘要", self._chip_latest_dict(chip_df), out)

        if warnings:
            self._section("警告", warnings, out)
            self._section("警告", warnings, raw)

        debug_logger.info(f"========== 分析完成 {code} ==========")
        sidecar = {"daily": daily_for_market_ctx, "basic_info": dict(info)}
        return "\n".join(out), "\n".join(raw), sidecar