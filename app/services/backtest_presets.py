# -*- coding: utf-8 -*-
"""回测台的「策略模板」（预先建好的表单参数）。GET /api/backtests/presets 返回；前端模板下拉同源渲染。

新增模板只改这里：``id`` 唯一，``strategy`` 取 "grid"（网格+倍投+目标止盈）或 "best_student"（优等生）。
"""

from __future__ import annotations

BACKTEST_PRESETS: list[dict] = [
    {
        "id": "grid_tp50",
        "name": "网格+倍投 · 浮盈50%止盈（默认）",
        "desc": "网格 5% · 4 层 · 2x 倍投 · 单股上限 5% · 初始 50% · 总仓上限 95% · 浮盈 50% 才整笔止盈（被套不卖）",
        "strategy": "grid",
        "params": {"grid_gap": 0.05, "grid_levels": 4, "mult": 2.0, "single_cap": 0.05, "init_exposure": 0.50,
                   "max_exposure": 0.95, "take_profit": 0.50, "after_exit": "reenter"},
    },
    {
        "id": "grid_light",
        "name": "网格 · 轻仓等额版（实证更好）",
        "desc": "网格 8% · 4 层 · 等额加仓（倍投 1x）· 初始 25% · 总仓上限 80% · 浮盈 50% 才整笔止盈",
        "strategy": "grid",
        "params": {"grid_gap": 0.08, "grid_levels": 4, "mult": 1.0, "single_cap": 0.05, "init_exposure": 0.25,
                   "max_exposure": 0.80, "take_profit": 0.50, "after_exit": "reenter"},
    },
    {
        "id": "grid_never_sell",
        "name": "网格+倍投 · 永不止盈（只买不卖）",
        "desc": "网格 5% · 4 层 · 2x 倍投 · 初始 50% · 总仓上限 95% · 不止盈不止损，一直持有",
        "strategy": "grid",
        "params": {"grid_gap": 0.05, "grid_levels": 4, "mult": 2.0, "single_cap": 0.05, "init_exposure": 0.50,
                   "max_exposure": 0.95, "take_profit": None, "after_exit": "reenter"},
    },
    {
        "id": "best_student_10y",
        "name": "优等生 · 十年持有（实际分红按市值再投）",
        "desc": "清单等权买入后不换仓；除权除息日按实际每股分红/送转入账（红利税按持有期），分红按当时市值占比再买入全部持仓；持有 10 年",
        "strategy": "best_student",
        "params": {"hold_years": 10.0, "reinvest_target": "all_by_mv"},
    },
    {
        "id": "best_student_10y_rebal",
        "name": "优等生 · 十年持有 + 季度再平衡（实证最优无择时版）",
        "desc": "实际分红按市值再投 + 每季度末把持仓调回等权（卖强买弱）；2016-2025 全池八年化约 7.2%",
        "strategy": "best_student",
        "params": {"hold_years": 10.0, "reinvest_target": "all_by_mv", "rebalance_per_year": 4},
    },
]

_PRESET_BY_ID = {p["id"]: p for p in BACKTEST_PRESETS}


def get_preset(preset_id: str) -> dict | None:
    return _PRESET_BY_ID.get(preset_id)
