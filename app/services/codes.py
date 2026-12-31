# -*- coding: utf-8 -*-
"""证券代码与币种（纯函数）：A 股 6 位数字；港股 ``02601.HK``（5 位 + .HK）。"""
from __future__ import annotations

from app.utils import normalize_zh_a_stock_code_6digit

HK_SUFFIX = ".HK"


def is_hk_code(code: str | None) -> bool:
    """港股代码：带 hk 前缀（hk02601）或 .hk 后缀（02601.HK）；纯 5 位数字按 A 股处理。"""
    s = str(code or "").strip().lower()
    return s.endswith(".hk") or (s.startswith("hk") and s[2:].isdigit() and len(s) > 2)


def hk_digits(code: str | None) -> str:
    """港股代码 → 5 位数字（02601）。"""
    digits = "".join(ch for ch in str(code or "") if ch.isdigit())
    return digits[-5:].zfill(5) if digits else ""


def normalize_holding_code(raw: str) -> str:
    """持仓代码规范化：港股 → ``02601.HK``；A 股 → 6 位数字。"""
    s = str(raw or "").strip()
    if is_hk_code(s):
        d = hk_digits(s)
        if not d:
            raise ValueError(f"无效港股代码: {raw!r}")
        return f"{d}{HK_SUFFIX}"
    return normalize_zh_a_stock_code_6digit(s)


def currency_of(code: str | None) -> str:
    return "HKD" if is_hk_code(code) else "CNY"


# 港股每手股数（board lot）。只收录已核实的常用代码；未收录 → None（调用方只能给估算股数并提示人工核对）。
HK_BOARD_LOTS: dict[str, int] = {
    "00005": 400,   # 汇丰控股
    "00386": 1000,  # 中国石油化工股份
    "00700": 100,   # 腾讯控股
    "00857": 1000,  # 中国石油股份
    "00883": 1000,  # 中国海洋石油
    "00939": 1000,  # 建设银行
    "00998": 1000,  # 中信银行
    "01288": 1000,  # 农业银行
    "01398": 1000,  # 工商银行
    "02318": 500,   # 中国平安 H
    "02388": 500,   # 中银香港
    "02601": 200,   # 中国太保 H
    "02628": 1000,  # 中国人寿 H
    "03988": 1000,  # 中国银行
}


def hk_board_lot(code: str | None) -> int | None:
    """港股每手股数；未配置返回 None（不默认按 100 股假装已取整）。"""
    if not is_hk_code(code):
        return None
    return HK_BOARD_LOTS.get(hk_digits(code))
