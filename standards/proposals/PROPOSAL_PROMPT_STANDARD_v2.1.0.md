> **已被 `PROPOSAL_PROMPT_STANDARD_v2.2.0.md` 取代（2026-12-31）** —— 保留作历史（v2.1.1 13 只实测）；v2.2 见新提案。

# 提案：研究标准 v2.1（最终版 · 个股默认 · 不读持仓 · S-SCORE 1.1）

> 状态：**提议（未生效）**。不修改现行 `POLICY.md` / `METHOD.md` / `PROTOCOL.md`；用户签字后才升版本 + changelog + 回归全绿。
> 提出：strategy_lab（2026-12-31）｜**取代** v2.0.0 / v1.1.0 / v1.0.0 / v0.4.0 提案（保留作历史）。
> 完整内容：`strategy_lab/prompt_rules/STANDARD_v2.1.md`（v2.1.1）、`SYSTEM_PROMPT_v2.1.md`、`rules_regression.py`（27/27 PASS）、`strategy_lab/scoring.py` + `scoring_2026-12-30.json`、`strategy_lab/v21_runs/`（13 只实测 + 迭代）、`AUDIT_2026-12-31.md`。

## 1. v2.1 相对 v2.0 的修正（按用户三点 + 13 只实测）

| 项 | v2.0 | v2.1（最终） |
| --- | --- | --- |
| 持仓 | 5 动作（含 HOLD/REDUCE）、POLICY/position_cap/再平衡 | **分析师不读持仓**；只 3 动作 **BUY / WAIT / AVOID**；不给仓位、不给卖出 |
| 默认场景 | 按申万一级分行业对话、行业判断、25–30 上限为主流程 | **默认 1–3 只单票**（无分组/无行业判断/无初筛）；**批量模式（行业分组、I-JUDGE、≤25–30/≤10–15）降为可选** |
| 打分 | S-SCORE 1.0：同行 = 同一任务里的股票（1 只票 N<5 无分、同票随问题集合变） | **S-SCORE 1.1：固定参照池**（anchor 冻结：同 data_as_of、同申万一级、非金融、fcf_yield 非空；当前 = 475 只候选池）；**单票不变**（T26）；顺序不变（T22）；N≥5 否则样本不足 |
| WAIT 可执行性 | 只写 WAIT | **v2.1.1（13 只实测后）：`wait_reason`（WAIT_EVIDENCE/WAIT_PRICE/WAIT_BOTH/WAIT_DATA）+ `next_trigger` + `distance_to_buy_pct`**（T27） |
| 证据/估值/敏感性/审计 | — | 不变（A=0/B=100 → 0 BUY/15 WAIT；min(3y,TTM)；10× 掉线等） |

## 2. 13 只实测（`strategy_lab/v21_runs/`）

- 版本 v2.1.0 跑 13 只（默认单票模式）→ **0 BUY / 13 WAIT / 0 AVOID**；12× 到价 6 只、**10× 到价 3 只**（格力 39.54<39.74 掉线）；S-SCORE：3 高（创业环保 97、神火 94、中国化学 90）/ 6 中 / 3 低 / 1 样本不足（中新集团 n=3<5）。
- 发现 4 问题：① WAIT 不写等什么；② 分数与可买性无关（97 分价高于买线 8.5%；50 分价在买线下 7.9%）；③ 补 A 后仍有 3 只在 10× 掉线；④ **瓶颈是数据工程（年报全文 90/215 页），不是 prompt**。
- 迭代 v2.1.1：只加 `wait_reason/next_trigger/distance_to_buy_pct`，不放松任何门槛。回归 25→27 项：**27/27 PASS**。

## 3. 映射到现行 standards

| 现行 | 动作 |
| --- | --- |
| `POLICY.md` | 不动（仓位/再平衡等组合层政策属于另一个模块） |
| `METHOD.md` v0.3.0 | → v2.1.0：4 公理→推论；AI 原理；证据 A 严格；3 动作词表；S-SCORE 1.1；I-JUDGE（批量）；VALUATION 1.0；VETO 1.0；CARD 0.2.0；TASK 1.0（仅批量）；`wait_reason`；回测门槛/审计现状；必要性审查 |
| `PROTOCOL.md` v0.2.0 | 系统提示词换 `SYSTEM_PROMPT_v2.1.md` |
| `schemas/decision_card` 0.2.0→0.3.0（可选） | `cover_price_12pct, weighted_total, wait_reason, next_trigger, distance_to_buy_pct, strategy.{industry_score, score_band, peers_n, reference_pool}` |
| `scripts/validate.py` | 语义校验 `B12=W/1.12²`；`BUY ⇒ 证据A ∧ price≤B15`；`action ∈ {BUY,WAIT,AVOID}`；WAIT 需 wait_reason/next_trigger |
| `tests/` | 并入 `rules_regression.py` 27 项；现有 24 passed/1 xfailed、全量 507 passed/1 xfailed 不得倒退 |
| 组合/持仓/再平衡/提醒 | 另案（不在本提案） |

## 4. 用户批准清单

- [ ] 批准「分析师不读持仓；只 3 动作 BUY / WAIT / AVOID；不给仓位/卖出」。
- [ ] 批准「默认 1–3 只单票；无行业分组/无行业判断；批量模式仅 ≥5–10 只可选」。
- [ ] 批准「S-SCORE 1.1 固定参照池 + N≥5 + 整数 0–100 + 分数≠动作 + 单票/顺序不变」。
- [ ] 批准「证据 A 严格（页数 100%+附注清单+独立抽核）→ 当前 A=0 / 0 BUY / 15 WAIT」与「BUY 需过敏感性门禁」。
- [ ] 批准「v2.1.1 的 wait_reason/next_trigger/distance_to_buy_pct」与 27 项回归并入 tests。
- [ ] 仍待你定：清单范围/是否允许后端扩展；POLICY（组合层）另行签字。

## 5. 未做（不得声称）

全 A 含退市历史池；独立数据审计；独立 LLM 红队 + 30–50 vignette；12 个月纸面组合；45 条预测 0/45 到期；红利税/停牌/涨跌停；组合/持仓层。**当前是探索性研究，不是实测有效。**
