> **已被 `PROPOSAL_PROMPT_STANDARD_v2.3.0.md` 取代（2026-12-31）** —— 保留作历史；v2.3 见新提案。

# 提案：研究标准 v2.2（候选最终版 · 个股默认 · 不读持仓 · 有效买线）

> 状态：**提议（未生效）**。不修改现行 `POLICY.md` / `METHOD.md` / `PROTOCOL.md`；用户签字后才升版本 + changelog + 回归全绿。
> 提出：strategy_lab，2026-12-31。**取代** v2.1.0 / v2.0.0 / v1.1.0 / v1.0.0 / v0.4.0 提案（仅作历史）。
> 依据：`strategy_lab/prompt_rules/STANDARD_v2.2.md`（standard@2.2.0-draft）｜`SYSTEM_PROMPT_v2.2.md`｜`rules_regression.py`（**32/32 PASS**）｜`strategy_lab/decision.py`（唯一动作裁决）｜`strategy_lab/evidence_audit/`（证据 A 补读 + 股息 TTM + V3 覆盖审计）｜`strategy_lab/v22_runs/`（15+2 只实测）｜`strategy_lab/scoring.py` + `scoring_2026-12-30.json`｜`strategy_lab/AUDIT_2026-12-31.md`。

## 1. v2.2 相对 v2.1.1 的改动（全部来自 13 只实测 + 证据 A 补读）

| 改动 | v2.1.1 | v2.2 | 依据 |
| --- | --- | --- | --- |
| 买入触发器 | 只写 B15；`next_trigger` 只写“按 B15 重评” | **有效买线 `B_eff` = min(12×基准、10×、14×、概率40/40/20、D2=0) 五档买线**；BUY 需现价 ≤ `B_eff`×1.005；`next_trigger` 写 `B_eff`+绑定档+距有效买线% | 13 只实测：12× 到价 6 只→10× 只剩 3 只；000933 看似差 2.8%、实际需 −10.5%；600970 看似差 0.5%、实际需 −8.7% |
| 证据 A 补读 | A=0（年报只解析 90/215 页）；全 B | 对 6 只到价候选补读 2025 年报全文（100% 页数）+ 附注清单 11 项 + 独立抽核 9/9 + 标准审计 → **5 A / 1 B**；601117 因康得新案连带索赔 51.47 亿+41.39 亿元未决未计提 → 重大 UNKNOWN → B（WAIT_DATA） | `evidence_audit/verdicts.json`、`EVIDENCE_A_REPORT.md` |
| 股息 TTM | 屏幕 `股息_2025A+股息_2026H1` | 按 **ex-date 窗口 (2025-12-30, 2026-12-30]** 逐只核对；15 只中 3 只修正：000651 2.000→3.000、600018 0.195→0.245、601117 0.216→0.211 | `dividend_ttm_audit.json` |
| V3 分红不可持续 | 仅 TTM FCF<分红 → 警告+kill；3 年覆盖未落地 | **3 年 FCF 合计 < 三年累计现金分红 → 硬否决 → AVOID**；TTM 不覆盖仍只是警告+kill。触发：600461（8.08<17.37 亿）、601717（47.94<57.31 亿）、603596（0.54<6.68 亿） | `dividend_cover_audit.json`；601717 证据 A 也 AVOID |
| 跨行业行业判断 | 旧 scoring demo 把 15 只跨行业名单硬套 I-JUDGE 公式 | **不得对跨行业名单套公式**：`industry_judgment_demo.applicable=false`（I-JUDGE 只用于批量单行业切片 n≥5） | `scoring_2026-12-30.json` |
| TTM 亏损 | 估值注释“取 3 年均值但不得 BUY”与 V2 硬红旗冲突 | 统一：**TTM 归母 ≤0 → V2 硬红旗 → AVOID** | `decision.py::decide` 边界测试 T28 |
| 动作/卡片 | 13 只 0 BUY/13 WAIT | 15 只：**3 BUY / 9 WAIT / 3 AVOID**；证据 A=5/B=10；卡片新增 `effective_buy_price / sensitivity / binding_scenario / buy_trigger / wait_reason / next_trigger / distance_to_trigger_pct / evidence_audit` | `cards/`、`final_picks.json`、`v22_runs/ANALYSES_v22.md` |

**没改的**：动作词表（BUY/WAIT/AVOID）、估值三情景公式（12×/10×/14×、25/50/25、B15/B12）、S-SCORE 1.1（固定 475 参照池，分值不变：3 高/7 中/4 低/1 样本不足）、证据 A 定义、不读持仓、默认 1–3 只、不输出行业判断、不跨行业总分、不给仓位/卖出；回测与审计数字未重跑（仍为探索性回测，不是实测）。

## 2. 实测结果（`v22_runs/`，数据日 2026-12-30）

- **最终 15 只**：**3 BUY**（000651 格力、601919 中远海控、600741 华域；均证据 A + 现价 ≤ 有效买线 + 无硬否决；格力仅低于最严 D2=0 线 0.3%，安全边际薄）；**9 WAIT**（601117 WAIT_DATA 重大 UNKNOWN；600970 WAIT_PRICE 证据 A 但需 ≤7.11；600874/000933/600987/601898/600062/601512/600018 WAIT_BOTH 证据 B+价格未到有效买线）；**3 AVOID**（600461/601717/603596，V3）。
- **边界 2 只**：600036 招商银行 → WAIT_DATA（金融不套本引擎；评分“不适用（金融）”）；601668 中国建筑 → AVOID（3 年累计 OCF/归母 0.34 < 0.6）。
- **分数与动作独立**：创业环保 97 分仍 WAIT；格力 50 分却 BUY；洪城环境 38 分且 V3→AVOID；中国化学 90 分却 WAIT_DATA。
- **回归**：`rules_regression.py` **32/32 PASS**（T01–T32；新增 T28 决策边界、T29 证据审计、T30 股息/V3、T31 产物一致性、T32 文档/版本）；`validate.py` 15 卡/账本/manifest 通过；`tests/test_round02_regression.py` 24 passed/1 xfailed 与全量 512 passed/1 xfailed 不倒退（本次不改 Stock_analysis_subq 代码）。

## 3. 映射到现行 standards（签字后）

| 文件 | 建议变更 |
| --- | --- |
| `POLICY.md` | **不改**（P1/P2/P4/P7 仍待用户签）；v2.2 的 10% 仓位上限仅临时口径，不在本提案生效 |
| `METHOD.md` | 证据 A 的独立抽核定义（PDF 原文 9 项）；TTM 股息 ex-date 窗口；V3 三年 FCF/累计分红；有效买线五档敏感性；V2 TTM 亏损；I-JUDGE 仅单行业切片 |
| `PROTOCOL.md` | 决策卡机器字段新增 `effective_buy_price / sensitivity / binding_scenario / buy_trigger / wait_reason / next_trigger / distance_to_trigger_pct / evidence_audit`；预测账本 P-03 用有效买线（AVOID 用 V3 修复）；动作枚举仍为 BUY/WAIT/AVOID（schema 历史枚举保留） |
| `changelog/*` | 若签字：记 standard 0.3.0→2.2.0-draft →（签字版）与 v2.2 changelog |

## 4. 签字清单与未做项

- [ ] 用户签字 v2.2（`STANDARD_v2.2.md` / `SYSTEM_PROMPT_v2.2.md`）
- [ ] 用户签 POLICY（P1 单票上限、P4 门槛、P7 A/H 合并）
- 未做（不得声称已做）：全 A 含退市历史池；第三方独立数据审计（本次为脚本+研究笔记自查）；独立上下文 LLM 红队 + 30–50 vignette 行为评测；2027 前瞻对账（0/45）；红利税/停牌/涨跌停模拟。
- **回测=探索性证据，不是实测**；证据 A 审计是研究审计，不是第三方审计意见；本文件不构成投资建议。

*提案（未生效），待用户签字。*
