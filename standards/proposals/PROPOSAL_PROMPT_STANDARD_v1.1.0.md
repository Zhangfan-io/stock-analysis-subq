# 提案：研究标准 v1.1.0（v1.0 审计更正版 · 21 项回归）

> ⚠ **已被 `PROPOSAL_PROMPT_STANDARD_v2.0.0.md`（最终版：第一性原理 + 统一打分 S-SCORE 1.0 + 任务协议 TASK 1.0）取代，保留作历史。**

> 状态：**提议（未生效）**。不修改现行 `POLICY.md`（v0.1.0-draft）/ `METHOD.md`（v0.3.0）/ `PROTOCOL.md`（v0.2.0）；用户签字后才升版本 + changelog + 回归全绿。
> 提出：strategy_lab（2026-12-31）｜**取代** `PROPOSAL_PROMPT_STANDARD_v1.0.0.md`（保留作历史）与 `PROPOSAL_METHOD_v0.4.0.md`。
> 完整内容：`strategy_lab/prompt_rules/STANDARD_v1.1.md`、`SYSTEM_PROMPT_v1.1.md`、`CORRIGENDUM_2026-12-31.md`、`rules_regression.py`（21/21 PASS）；审计：`strategy_lab/AUDIT_2026-12-31.md`、`audit_results.json`。

## 1. v1.0 → v1.1 的更正（为什么不能按 v1.0 签）

| v1.0（错） | 实测（`audit_results.json`） | v1.1 |
| --- | --- | --- |
| 证据 A =「年报全文已读」；strict_top100 = 94 A / 6 B | 94 只 full 年报**中位只解析 90 / 215.5 页（42.2%，范围 23–90%）、0 只读完**；6 只 read=total 是 4–16 页摘要 | **A = 页数覆盖 100% + 关键附注清单（关联交易/担保/或有/收入确认/客户集中/关键审计事项）+ 独立抽核 + 标准审计**；实测 **A=0、100 只全 B** |
| 最终 15 只：9 A / 6 B；3 只条件 BUY（000651、601919、600741） | 严格口径全部 B | **0 BUY / 15 WAIT**；价格到线 6 只但证据 B 不得 BUY；10× 倍数下价格到线仅 3 只（601117、601919、600741），格力 39.54<39.74 掉线 → 加 **BUY 敏感性门禁** |
| BUY 只看 12× 买线 | 10× 买线全局下移 ~8% | BUY 还需过 10×/12×/14×、概率、D2 敏感性门禁 |
| 18/18 回归 PASS（T05/T06 断言 94 A、3 BUY） | 测试测的是旧实现，不是规则定义 | 21 项：新增 **T19 页数门禁（A=0/B=100）**、**T20 敏感性（12×→6 只，10×→3 只）**、**T21 审计数字一致**；T05/T06/T15/T17 重写 |
| 回测 25.5% 被当“效果” | 池子 457/475（96.2%）来自 2026 shortlist；DSR N=20/50/100/200 = 0.982/0.969/0.956/0.941；超额 bootstrap 95% CI [−0.03, 20.55]%；t=1.65；4 因子 R²=0.60、HML beta 0.58（t=4.19）、alpha 6.31%/年（t=1.61）；25.7% 煤炭 | **回测 = 探索性证据，不是实测**；写进 §0 原则 8 与 §11.4；`TRIALS_REGISTRY.md` 登记 20 轮 + 55 探针；只有 2027 前瞻对账 + 独立数据审计后才可称“实测有效” |

## 2. 落到现行 standards 的映射

| 现行文件 | 提议动作 |
| --- | --- |
| `POLICY.md` | **不动**（P1–P7 仍待用户签） |
| `METHOD.md` v0.3.0 → v1.1.0 | 换 §2.2 证据等级（页数 100% + 附注清单 + 独立抽核）；§4/§5 估值：`eps_used=min(3y,TTM)`、TTM≤0 不得 BUY、FCF 3 年均值、分红>FCF 警告、BUY 敏感性门禁；§3.1 回测前置门槛；§11 失效模式+审计自曝（选择偏差、DSR、bootstrap、因子归因） |
| `PROTOCOL.md` v0.2.0 → v1.1.0 | §7 系统提示词换 `SYSTEM_PROMPT_v1.1.md`；保留 11 条原则；补“回测≠实测、LLM 不打分/不改名单” |
| `schemas/decision_card` 0.2.0 → 0.3.0（可选字段） | `cover_price_12pct、weighted_total、strategy.{eps_norm_3y,eps_ttm,eps_cons_used,fcf_yield_pct,fcf3_yield_pct}、position_cap_note` |
| `scripts/validate.py` | 语义校验：加 `B12 = W/1.12²`；`BUY ⇒ evidence A ∧ price≤B15 ∧ position_cap_pct & note` |
| `tests/` | 并入 `rules_regression.py` 21 项为 `test_prompt_rules_v11.py`；`test_round02_regression.py` 现状 24 passed/1 xfailed、全量 507 passed/1 xfailed 不得倒退 |
| 业务代码 `12/13/16/17/18/20` | 另开工程变更（见 `PIPELINE_REVIEW.md` 13 项）；本轮未改 |

## 3. 用户批准清单（勾选/回复）

- [ ] 批准证据 A 的**页数 100% + 关键附注清单 + 独立抽核**定义（否则一律 B）。
- [ ] 批准「当前 A=0 → 0 BUY / 15 WAIT」作为 2026-12-30 名单的正式研究结论（此前 3 只条件 BUY 作废）。
- [ ] 批准 BUY 的**敏感性门禁**（10×/12×/14×、概率、D2 各档下现价仍 ≤ B15）与「BUY 需 证据 A + 到价 + 无硬否决」。
- [ ] 批准「回测 = 探索性证据、实测 = 前瞻对账 + 独立审计」的措辞；批准把选择偏差（457/475）、DSR、bootstrap、因子归因写进标准。
- [ ] 批准 v1.1.0 升版（METHOD/PROTOCOL）+ 21 项回归并入 tests；**仍未签的 POLICY（P1/P4/P7）请你先选**，否则 12%/15%/10% 继续是临时口径。
- [ ] 是否允许下一阶段抓全 A（含退市）历史数据重建 universe（否则结论只保留“条件于 475 赢家池”）。

## 4. 未做/不能声称的

- 未重建全 A 含退市历史池；未做独立 LLM 红队行为评测（30–50 vignettes 违规率）；45 条预测 0 条到期；无纸面组合 12 个月跟踪；未含红利税/停牌/涨跌停。
- 因此 v1.1 只保证「规则自洽 + 产物一致 + 错误已降级」，**不保证 alpha**；任何“实测有效/可信任实盘”的说法都要等前瞻结果。

---

*复核：`strategy_lab/audit_2026-12-31.py`、`prompt_rules/rules_regression.py`（21/21）、`standards/scripts/validate.py all`。*
