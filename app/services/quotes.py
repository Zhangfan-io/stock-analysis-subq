# -*- coding: utf-8 -*-
"""实时行情适配器：腾讯 ``qt.gtimg.cn``（A 股 sh/sz/bj + 港股 hk + 港币人民币 whHKDCNY）。

唯一的实时行情来源；失败静默返回空，调用方退回日线收盘价（不引入其他源，不做多源兼容）。
"""
from __future__ import annotations

import math

from app.services.codes import hk_digits, is_hk_code
from app.services.market_service import _no_proxy, exchange_prefix

DEFAULT_HKD_CNY = 0.92  # 实时汇率取不到时的兜底；快照里会标 source=默认


class TencentRealtimeQuotes:
    """``fetch(codes)`` → ``{"quotes": {code: {price, prev_close, change_pct, quote_time, name}}, "fx": {"HKDCNY": rate}}``。"""

    URL = "https://qt.gtimg.cn/q="

    def __init__(self, timeout: float = 6.0):
        self.timeout = timeout

    @staticmethod
    def _symbol_for(code: str) -> str | None:
        if is_hk_code(code):
            d = hk_digits(code)
            return ("hk" + d) if d else None
        if len(code) == 6 and code.isdigit():
            return exchange_prefix(code) + code
        return None

    def fetch(self, codes: list[str]) -> dict:
        out: dict = {"quotes": {}, "fx": {}}
        sym_to_code: dict[str, str] = {}
        for c in codes:
            sym = self._symbol_for(c)
            if sym:
                sym_to_code[sym] = c
        # 即使没有股票代码也请求一次汇率（港股扣款/折算要用）
        query = ",".join(list(dict.fromkeys(list(sym_to_code) + ["whHKDCNY"])))
        try:
            import requests
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            with _no_proxy():
                resp = requests.get(self.URL + query, verify=False, timeout=self.timeout)
            text = resp.content.decode("gbk", "replace")
        except Exception:
            return out

        for chunk in text.split(";"):
            chunk = chunk.strip()
            if not chunk.startswith("v_") or "=" not in chunk:
                continue
            key, _, rest = chunk.partition("=")
            sym = key[2:].strip()
            parts = rest.strip().strip('"').split("~")
            if sym == "whHKDCNY":
                if len(parts) > 3:
                    try:
                        rate = float(parts[3])
                        if math.isfinite(rate) and rate > 0:
                            out["fx"]["HKDCNY"] = rate
                    except (TypeError, ValueError):
                        pass
                continue
            code = sym_to_code.get(sym)
            if not code or len(parts) < 5:
                continue
            try:
                price = float(parts[3])
                prev = float(parts[4])
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(price) and price > 0):
                continue
            change_pct = None
            if len(parts) > 32:
                try:
                    change_pct = float(parts[32])
                except (TypeError, ValueError):
                    change_pct = None
            out["quotes"][code] = {
                "price": price,
                "prev_close": prev if (math.isfinite(prev) and prev > 0) else price,
                "change_pct": change_pct,
                "quote_time": parts[30] if len(parts) > 30 else None,
                "name": parts[1] or None,
            }
        return out


def fetch_hkd_cny(quote_provider) -> float | None:
    """向行情源取一次 HKD→CNY 实时汇率；取不到返回 None（不抛错）。"""
    if quote_provider is None:
        return None
    try:
        res = quote_provider.fetch([])
        rate = float((res.get("fx") or {}).get("HKDCNY") or 0)
        if math.isfinite(rate) and rate > 0:
            return rate
    except Exception:
        pass
    return None
