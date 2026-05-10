from __future__ import annotations

import json
import math
import re
from datetime import datetime

import pandas as pd


def standardize_zh_a_daily_df(df: pd.DataFrame | None) -> pd.DataFrame:
    """将 AkShare `stock_value_em` / 旧版 `stock_zh_a_hist` 等返回列统一为：日期、开盘、收盘、最高、最低、成交量。

    与 `StockThinkInfoFetcher` 使用的列约定一致，避免英文列名或东财字段变更导致技术指标全空。
    估值日频表仅有收盘价时，用收盘价补齐开盘/最高/最低，便于均线与回测买入价字段。
    """
    if df is None or df.empty:
        return pd.DataFrame()
    d = df.copy()
    if isinstance(d.index, pd.DatetimeIndex) and "日期" not in d.columns:
        d = d.reset_index()
        first = d.columns[0]
        if str(first).lower() in ("index", "level_0", "date") or "日期" not in d.columns:
            d = d.rename(columns={first: "日期"})

    def col(*names: str) -> str | None:
        lower_map = {str(c).strip().lower(): c for c in d.columns}
        for n in names:
            if n.lower() in lower_map:
                return lower_map[n.lower()]
        return None

    c_date = col("日期", "date", "trade_date", "数据日期")
    c_open = col("开盘", "open")
    c_close = col("收盘", "close", "当日收盘价", "收盘价")
    c_high = col("最高", "high")
    c_low = col("最低", "low")
    c_vol = col("成交量", "volume", "vol", "turnover_volume")

    out = pd.DataFrame()
    if c_date is not None:
        out["日期"] = pd.to_datetime(d[c_date], errors="coerce")
    else:
        out["日期"] = pd.NaT
    for target, src, default in (
        ("开盘", c_open, float("nan")),
        ("收盘", c_close, float("nan")),
        ("最高", c_high, float("nan")),
        ("最低", c_low, float("nan")),
        ("成交量", c_vol, 0.0),
    ):
        if src is not None:
            out[target] = pd.to_numeric(d[src], errors="coerce")
        else:
            out[target] = default
    out = out.dropna(subset=["日期"], how="all")
    if not out.empty and "收盘" in out.columns:
        close = pd.to_numeric(out["收盘"], errors="coerce")
        for col in ("开盘", "最高", "最低"):
            if col not in out.columns:
                continue
            s = pd.to_numeric(out[col], errors="coerce")
            out[col] = s.where(s.notna(), close)
    return out


def normalize_zh_a_stock_code_6digit(raw: str) -> str:
    """东财 / AkShare A 股接口常用 6 位数字代码；去掉 sh/sz/bj 前缀并 zfill(6)。

    与 AkShare 接口约定一致（6 位 symbol、无 sh/sz 前缀），参见
    https://akshare.akfamily.xyz/introduction.html
    """
    s = str(raw or "").strip().lower()
    for pref in ("sh", "sz", "bj"):
        if s.startswith(pref) and len(s) > len(pref):
            s = s[len(pref) :]
            break
    digits = "".join(ch for ch in s if ch.isdigit())
    if not digits:
        raise ValueError(f"无效股票代码（无法解析为数字）: {raw!r}")
    if len(digits) > 6:
        digits = digits[-6:]
    return digits.zfill(6)


def dataframe_column_ci(frame: pd.DataFrame, *candidates: str) -> str | None:
    """在 DataFrame 列名中按不区分大小写匹配第一个存在的候选名。"""
    lower = {str(c).strip().lower(): c for c in frame.columns}
    for cand in candidates:
        if cand.lower() in lower:
            return lower[cand.lower()]
    return None


def akshare_stock_individual_info_em_df_to_dict(frame: pd.DataFrame | None) -> dict:
    """将 ``ak.stock_individual_info_em`` 返回的 DataFrame 转为 ``{指标名: 值}``。

    兼容 item/value、项目/值、指标/值及东财列名微调（列名不区分大小写）。

    **维护 / AI**：本函数与 ``market_service.fetch_basic_info``、``stock_think_info_fetcher`` 耦合；
    若东财改版列名，应在此集中兼容，勿在调用方硬编码新列名绕过本函数。
    """
    if frame is None or frame.empty:
        return {}
    c_item = dataframe_column_ci(frame, "item", "项目", "指标", "名称", "字段", "index")
    c_val = dataframe_column_ci(frame, "value", "值", "数据")
    if c_item and c_val:
        out: dict = {}
        for _, row in frame.iterrows():
            item = str(row.get(c_item, "") or "").strip()
            if not item:
                continue
            out[item] = row.get(c_val)
        if out:
            return out
    if frame.shape[0] == 1 and len(frame.columns) >= 3:
        row = frame.iloc[0]
        return {str(k): row[k] for k in frame.columns if pd.notna(row.get(k))}
    if len(frame.columns) == 2:
        a, b = frame.columns[0], frame.columns[1]
        out = {}
        for _, row in frame.iterrows():
            k = str(row[a]).strip()
            if k:
                out[k] = row[b]
        return out
    return {}


def sanitize_for_json(obj: object) -> object:
    """递归去除 NaN/Inf、时间戳转 ISO，便于写入 JSON 或拼进 LLM 上下文（避免非法 JSON token）。"""
    if obj is None:
        return None
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {str(k): sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_for_json(x) for x in obj]
    if isinstance(obj, (datetime, pd.Timestamp)):
        if isinstance(obj, pd.Timestamp):
            if pd.isna(obj):
                return None
            return obj.to_pydatetime().isoformat(sep=" ", timespec="seconds")
        return obj.isoformat(sep=" ", timespec="seconds")
    if isinstance(obj, (int, str, bool)):
        return obj
    try:
        if bool(pd.isna(obj)):
            return None
    except Exception:
        pass
    return str(obj)


SIGNAL_ALIASES = {
    "buy": "买入",
    "bullish": "买入",
    "增持": "买入",
    "买入": "买入",
    "sell": "卖出",
    "bearish": "卖出",
    "减持": "卖出",
    "卖出": "卖出",
    "hold": "持有",
    "neutral": "持有",
    "持有": "持有",
    "观望": "持有",
}


def utcnow() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def parse_signal_payload(text: str) -> tuple[str | None, float | None, dict]:
    payload: dict = {}
    json_candidates = []

    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    json_candidates.extend(fenced)
    inline = re.findall(r"\{[\s\S]*?\}", text)
    json_candidates.extend(inline)

    for candidate in reversed(json_candidates):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                payload = parsed
                break
        except Exception:
            continue

    signal = None
    confidence = None

    # 新模板输出 composite_score 与显式 signal/confidence 字段，优先使用
    if payload:
        cs = payload.get("composite_score")
        explicit_signal = payload.get("signal")
        explicit_conf = payload.get("confidence")

        if isinstance(explicit_signal, str):
            signal = SIGNAL_ALIASES.get(
                explicit_signal.strip().lower(),
                SIGNAL_ALIASES.get(explicit_signal.strip(), explicit_signal.strip()),
            )
        if signal is None and cs is not None:
            try:
                score = float(cs)
                if score >= 65:
                    signal = "买入"
                elif score >= 45:
                    signal = "持有"
                else:
                    signal = "卖出"
            except (TypeError, ValueError):
                pass

        if isinstance(explicit_conf, (int, float)):
            confidence = float(explicit_conf)
        elif cs is not None:
            try:
                confidence = round(float(cs) / 100, 4)
            except (TypeError, ValueError):
                pass

    for key in ("交易信号", "recommendation", "action"):
        if signal:
            break
        value = payload.get(key) if payload else None
        if isinstance(value, str):
            signal = SIGNAL_ALIASES.get(value.strip().lower(), SIGNAL_ALIASES.get(value.strip(), value.strip()))
            break

    if signal is None:
        signal_match = re.search(r"(交易信号|signal|建议)\s*[:：]\s*(买入|卖出|持有|buy|sell|hold|bullish|bearish|neutral)", text, re.IGNORECASE)
        if signal_match:
            raw_signal = signal_match.group(2)
            signal = SIGNAL_ALIASES.get(raw_signal.strip().lower(), SIGNAL_ALIASES.get(raw_signal.strip(), raw_signal.strip()))

    if signal is None:
        natural_patterns = [
            (r"建议[^。\n]{0,20}(买入|增持)", "买入"),
            (r"建议[^。\n]{0,20}(卖出|减持)", "卖出"),
            (r"建议[^。\n]{0,20}(持有|观望)", "持有"),
        ]
        for pattern, mapped in natural_patterns:
            if re.search(pattern, text):
                signal = mapped
                break

    for key in ("confidence", "置信度", "confidence_score"):
        value = payload.get(key) if payload else None
        if isinstance(value, (float, int)):
            confidence = float(value)
            break
        if isinstance(value, str):
            confidence = _parse_confidence_number(value)
            if confidence is not None:
                break

    if confidence is None:
        confidence_match = re.search(r"(confidence|置信度)\s*[:：]\s*([0-9]+(?:\.[0-9]+)?%?)", text, re.IGNORECASE)
        if confidence_match:
            confidence = _parse_confidence_number(confidence_match.group(2))

    if confidence is None:
        confidence = 0.5

    confidence = max(0.0, min(1.0, float(confidence))) if confidence is not None else None
    return signal, confidence, payload


def _parse_confidence_number(raw: str) -> float | None:
    try:
        value = raw.strip()
        if value.endswith("%"):
            return float(value[:-1]) / 100
        number = float(value)
        return number / 100 if number > 1 else number
    except Exception:
        return None


def compute_technical_snapshot(df: pd.DataFrame) -> dict:
    frame = df.copy()
    frame["收盘"] = pd.to_numeric(frame["收盘"], errors="coerce")
    frame["开盘"] = pd.to_numeric(frame["开盘"], errors="coerce")
    frame["最高"] = pd.to_numeric(frame["最高"], errors="coerce")
    frame["最低"] = pd.to_numeric(frame["最低"], errors="coerce")
    frame["成交量"] = pd.to_numeric(frame["成交量"], errors="coerce")
    frame = frame.dropna(subset=["收盘", "开盘"]).reset_index(drop=True)

    if frame.empty:
        return {}

    for period in (5, 20, 60):
        frame[f"ma{period}"] = frame["收盘"].rolling(period).mean()

    latest = frame.iloc[-1]
    result = {
        "latest_close": round(float(latest["收盘"]), 2),
        "latest_open": round(float(latest["开盘"]), 2),
        "latest_high": round(float(latest["最高"]), 2),
        "latest_low": round(float(latest["最低"]), 2),
        "latest_volume": round(float(latest["成交量"]), 2),
        "ma5": _rounded(latest.get("ma5")),
        "ma20": _rounded(latest.get("ma20")),
        "ma60": _rounded(latest.get("ma60")),
        "return_20d": _window_return(frame, 20),
        "return_60d": _window_return(frame, 60),
        "volatility_20d": _annualized_vol(frame, 20),
        "volume_ratio_20d": _volume_ratio(frame, 20),
    }
    return result


def _rounded(value: object) -> float | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    try:
        return round(float(value), 4)
    except Exception:
        return None


def _window_return(df: pd.DataFrame, window: int) -> float | None:
    if len(df) <= window:
        return None
    start = float(df.iloc[-window - 1]["收盘"])
    end = float(df.iloc[-1]["收盘"])
    return round((end / start - 1) * 100, 2)


def _annualized_vol(df: pd.DataFrame, window: int) -> float | None:
    if len(df) <= window:
        return None
    returns = df["收盘"].pct_change().dropna().tail(window)
    if returns.empty:
        return None
    return round(float(returns.std() * (252**0.5) * 100), 2)


def _volume_ratio(df: pd.DataFrame, window: int) -> float | None:
    if len(df) <= window:
        return None
    baseline = df["成交量"].tail(window).mean()
    if baseline == 0:
        return None
    return round(float(df.iloc[-1]["成交量"] / baseline), 2)


def build_market_context_dict(
    stock_code: str,
    stock_name: str,
    cutoff: datetime,
    *,
    daily: pd.DataFrame,
    basic_info: dict | None = None,
) -> dict:
    """由已拉取的日线生成结构化 JSON（无网络）；供分析落库与 AI 附录，与 ``market_snapshot`` 字段兼容。"""
    d = daily.copy() if daily is not None else pd.DataFrame()
    if d.empty:
        d = pd.DataFrame(columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])
    else:
        d = standardize_zh_a_daily_df(d)
        if d.empty:
            d = pd.DataFrame(columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])
    technical = compute_technical_snapshot(d) or {}
    info = dict(basic_info) if basic_info is not None else {}
    recent_prices: list = []
    if not d.empty:
        recent_prices = sanitize_for_json(d.tail(10).to_dict(orient="records"))  # type: ignore[assignment]
        if not isinstance(recent_prices, list):
            recent_prices = []
    warning = ""
    if not recent_prices:
        warning = "无可用日线或近10日K线为空。"
    return sanitize_for_json(
        {
            "stock_code": stock_code,
            "stock_name": stock_name,
            "cutoff": cutoff.isoformat(sep=" "),
            "basic_info": info,
            "technical": technical,
            "recent_prices": recent_prices,
            "data_source": "akshare",
            "warning": warning,
        }
    )
