# -*- coding: utf-8 -*-
"""回测台前端契约：策略入口（网格 / 优等生 / 策略模板）别在改版时被误删。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_index_has_strategy_and_preset_controls():
    html = _read("app/templates/index.html")
    for token in ['id="bt-strategy"', 'value="grid"', 'value="best_student"', 'id="bt-preset"', 'id="bt-grid-panel"',
                  'id="bt-grid-gap"', 'id="bt-grid-levels"', 'id="bt-grid-mult"', 'id="bt-grid-cap"',
                  'id="bt-grid-init"', 'id="bt-grid-maxexp"', 'id="bt-grid-tp"', 'id="bt-grid-after"',
                  'value="reenter"', 'value="retire"', 'id="bt-bs-panel"', 'id="bt-bs-years"',
                  'id="bt-bs-tp"', 'id="bt-bs-tpf"', 'id="bt-bs-trail"', 'id="bt-bs-rebal"',
                  'id="bt-bs-strail"', 'id="bt-bs-indcap"', 'id="bt-bs-rtarget"', 'value="all_by_mv"']:
        assert token in html, token
    # 临时兼容的「假设股息率 / 分红口径」已删掉，不再出现在界面上
    for gone in ('id="bt-bs-div"', 'id="bt-bs-freq"', 'id="bt-bs-dmode"', '假设分红率'):
        assert gone not in html, gone
    # 与原持有模式控件并存（不破坏原有固定持有期回测）
    assert 'id="bt-mode"' in html


def test_app_js_wires_grid_and_best_student_payload():
    js = _read("app/static/app.js")
    for token in ["bt-strategy", "payload.strategy = 'grid'", "payload.grid_params", "grid_gap:",
                  "take_profit:", "after_exit:", "grid: '网格倍投'", "best_student: '优等生'", "bt-grid-panel",
                  "payload.strategy = 'best_student'", "payload.best_student_params", "hold_years:",
                  "bt-bs-panel", "reinvest_target: document.getElementById('bt-bs-rtarget')?.value || 'all_by_mv'",
                  "take_profit_pct: ratioOrNull('bt-bs-tp')", "trailing_stop_pct: ratioOrNull('bt-bs-trail')",
                  "stock_trailing_stop_pct: ratioOrNull('bt-bs-strail')", "industry_cap: ratioOrNull('bt-bs-indcap')",
                  "rebalance_per_year: Math.round(num('bt-bs-rebal', 0))", "take_profit_fraction:",
                  "gridPanel.classList.toggle('hidden', !isGrid)", "bsPanel.classList.toggle('hidden', !isBest)"]:
        assert token in js, token
    # 优等生 payload 里不再有假设股息率 / 分红口径开关
    for gone in ("dividend_yield:", "dividend_mode:", "bt-bs-dmode", "bt-bs-div", "bt-bs-freq"):
        assert gone not in js, gone
    # 策略模板：从 /backtests/presets 拉取并套用到表单
    for token in ["loadBtPresets", "applyBtPreset", "BT_PRESETS", "'/backtests/presets'", "bt-preset", "已套用模板"]:
        assert token in js, token
    # 网格 / 优等生策略时都要求填买入日期
    assert "网格回测必须填写" in js and "优等生策略必须填写" in js
