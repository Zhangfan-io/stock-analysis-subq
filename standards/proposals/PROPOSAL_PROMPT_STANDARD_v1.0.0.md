# 提案：研究标准 v1.0.0（20 轮收敛版 · 提示词 + 规则 + 回归）

> ⚠ **已被 `PROPOSAL_PROMPT_STANDARD_v1.1.0.md`（2026-12-31 审计更正）取代，勿据此签字。** 原因：v1.0 的「94 A / 3 只条件 BUY」不成立——94 只 full 年报中位只解析 90/215.5 页、0 只读完 → 严格 A=0、全部 B → **0 BUY / 15 WAIT**；`rules_regression.py` 改为 21 项。详见 `strategy_lab/prompt_rules/CORRIGENDUM_2026-12-31.md`、`strategy_lab/AUDIT_2026-12-31.md`。

> 状态：**提议（未生效）**。不修改现行 `POLICY.md`（v0.1.0-draft）/ `METHOD.md`（v0.3.0）/ `PROTOCOL.md`（v0.2.0）；用户签字后才升版本 + changelog + 回归全绿。
> 提出：strategy_lab（2026-12-31）｜**本提案整合并取代** `PROPOSAL_METHOD_v0.4.0.md` 中的规则建议；v0.4.0 文件保留作历史。
> 完整内容（不复制进 standards，先看这里）：
> - `strategy_lab/prompt_rules/SYSTEM_PROMPT_v1.0.md`（可粘贴短提示词）
> - `strategy_lab/prompt_rules/STANDARD_v1.0.md`（全文）
> - `strategy_lab/prompt_rules/rules_regression.py`（18 项回归，已 18/18 PASS）
> - `strategy_lab/prompt_rules/ITERATIONS.md`（v0.1→v1.0 迭代与红队记录）
> - `strategy_lab/FINAL_REPORT.md` + `rounds/ROUNDS_REPORT.md`（20 轮实测底座）

## 1. 为什么需要 v1.0（不是修补旧规则，而是换掉不合理的规则）

20 轮实测（475 只候选池、2020-05~2026-12、点时、含费用）给出的事实：
- **有效**：FCF 收益率排序（26.6%/年，超额等权 +11.6pp）；EV/EBIT（19.4%，+4.5pp）；轻量估值纪律（`min(3y, TTM)`）+ top15 + 市值≥50 亿 + 5/11 月调仓 → **25.5%/年、Sharpe 1.16、回撤 −17.2%、验证期 +8.0pp**。
- **无效/有害**：低 PE 仅 +1.1pp；纯质量（ROE）−11.5pp；F-score≥6（23.8%）、F-score≥7（18.5%）、负债率<60%（19.0%）都低于不过滤的 FCFy（26.6%）；行业上限 2 只（验证 +1.7pp）。
- **旧流程的 13 个问题**（见 `strategy_lab/PIPELINE_REVIEW.md`）：证据等级按研报机构数、卖方覆盖门槛仍在、跨行业一位小数总榜、Q3 年化 PE 进价值分、股息跨期 TTM、一致预期简单均值、旧 agent 60% 预排名、盲预测与对照未分离、摘要与全文混同、股本/公告日字段坑…

因此 v1.0 不是「把旧规则抄一遍」，而是明确：
1. **删**：研报覆盖门槛 / 研报机构数进证据等级 / 跨行业总分 / Q3 年化进最终分 / 3 年均值无 TTM 约束 / 单年 FCF 当可持续 / 分红>FCF 仍称可持续。
2. **立**：证据只看原始文件覆盖（94 A/6 B）；`eps_used = min(3 年正常化 EPS, TTM EPS)`、TTM≤0 不得 BUY；`W=Σp×(F+D2)`、`B15=W/1.15²`、`B12=W/1.12²`；动作优先级表（先否决→再赔率→后动作）；18 问自检；规则变更的回测前置门槛（≥5 年、训练/验证、费用、双基准、稳健性）。
3. **分层**：短提示词（态度/顺序/自检）+ 标准（口径/公式）+ 契约与回归（schema/validate/rules_regression/回测）；**LLM 不打分、不改名单、不改数**。

## 2. 落到现行 standards 的映射（若批准）

| 现行文件 | 提议动作 | 对应 |
| --- | --- | --- |
| `POLICY.md` | **不动**（只有用户能签；P1–P7 仍待用户选择） | — |
| `METHOD.md` v0.3.0 | → v1.0.0：替换 §2.2 证据等级、§3 决策卡、§5 口径、§10 backlog；新增 §3.1 回测前置门槛、§11 失效模式 | `STANDARD_v1.0.md` |
| `PROTOCOL.md` v0.2.0 | → v1.0.0：§7 系统提示词替换为 `SYSTEM_PROMPT_v1.0.md`；原则表保留（11 条仍成立）并补 18 问自检入口 | `SYSTEM_PROMPT_v1.0.md` |
| `schemas/decision_card.schema.json` | 升 0.3.0（可选字段）：`cover_price_12pct、weighted_total、eps_used? / strategy.{eps_norm_3y,eps_ttm,eps_cons_used,fcf_yield_pct,fcf3_yield_pct}、position_cap_note` | 现有 0.2.0 卡已通过；新字段向后兼容 |
| `scripts/validate.py` | 语义校验增加 `B12 = W/1.12²`；`evidence A ⇔ BUY`（已有）；`BUY ⇒ position_cap_pct & note` | — |
| 业务代码 `12/13/16/17/18/20` | 另开工程变更：按 `PIPELINE_REVIEW.md` 13 项（不在本轮改） | — |
| `tests/` | 新增 `test_prompt_rules_v1.py`（把 `rules_regression.py` 的 18 项并入 pytest；同步跑 `test_round02_regression.py`） | 18 项 |

## 3. 需要用户批准的清单（勾选/回复即可）

- [ ] 批准「证据等级只看原始文件覆盖（94 A / 6 B；研报仅 S3 对照）」→ 废弃研报覆盖门槛与研报评级。
- [ ] 批准「`eps_used=min(3y,TTM)` + 固定 12×/10×0.75×/14×1.15× + 25/50/25 + 买线公式」作为统一估值口径（金融另案）。
- [ ] 批准「动作优先级表 / BUY 三条件（证据A+到价+无硬否决）/ POLICY 未签只给条件值」。
- [ ] 批准「规则变更回测前置门槛（≥5 年、训练/验证、0.2% 费用、等权+指数双基准、稳健性）」。
- [ ] 批准把 18 项回归并入 `tests/` 并在批准后升 METHOD/PROTOCOL v1.0.0（若只想先小改：可只批准其中一条，逐条升 MINOR）。
- [ ] 仍待你拍板 POLICY：P1 单票上限（A/B/C/D）、P4 门槛（12/15% 是否照用）、P2 70/30 路径、P3 再平衡 vs 逻辑优先、P7 A/H 合并与港股手数。

## 4. 批准/未批准的后果

- **未批准**：现行 v0.3.0/v0.2.0 继续生效；本提案与 `strategy_lab` 只作研究记录，不进选股流水线/提醒主链路/预测账本正式版。
- **批准后**：按 §2 升版本 + 写 changelog + 跑 `tests/test_round02_regression.py`（现状 24 passed/1 xfailed；全量 507 passed/1 xfailed 不得倒退）+ `prompt_rules/rules_regression.py` 18/18；轮前冻结、轮中不改。
- **不批准但认可策略结果**：可只把 `strategy_lab` 的 15 只候选 + 3 只条件 BUY 当研究观察项，仍按现行 POLICY（未签）执行「只记录、不出仓位/卖出指令」。

## 5. 已知局限（批准也需带上的话）

475 只当前候选池（选择/幸存者偏差）、6.6 年 21 期、验证期被设计后期参考、历史分红缺失、估值均价近似、删煤炭后 19.4%（+4.5pp）、仅 5 月 27.0%/3 次 27.2% 略高于 5+11 月 25.5%、机械倍数非内在价值、概率未校准（Brier 待 2027 对账）。**不得外推成全市场 alpha。**

---

*引用证据：`strategy_lab/rounds/ROUNDS_REPORT.md`、`rounds/robustness.json`、`final_picks.json`、`cards/`、`PIPELINE_REVIEW.md`、`RESEARCH_NOTES.md`。*
