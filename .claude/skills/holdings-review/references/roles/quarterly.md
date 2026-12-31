# 角色：季度复盘（Quarterly）

在季度再平衡日前后（到期前 7 天内，`python -m app.cli pending` 会提示 `rebalance` 任务）或用户要求深入复核时使用；日常复核用轻量流程即可。`task` 写 `quarterly`。

## 额外检查清单

1. **上次判断验证**：`python -m app.cli report list` 看上次每只持仓的状态；对照 `report show <上次报告>` 与本期事实——上次说 `watch` 的变量是好转了还是恶化了？上次 `unknown` 的缺口补上了吗？在报告「逐只持仓」里写一句“上次状态 → 本次状态及原因”。
2. **逻辑档案是否需要更新**：对照最新财报/经营数据（有可靠出处才写），判断买入理由/卖出条件/目标价/估值区间/目标权重是否仍适用；需要改就写 `thesis_update` 提案。
3. **政策自洽性核查**：拿 `python -m app.cli policy` 的 `stock_target / single_stock_cap / single_stock_cap_multiple` 与当前持仓数、单票目标权重对照——例如“单票上限 × 持仓数 < 股票目标”或“尚未录入债券/现金”。发现矛盾时在「需要你决定的事」里说明，必要时提 `policy_update` 提案（`rationale` 写清矛盾，`evidence` 引上下文/政策数字）。
4. **再平衡清单引用**：`python -m app.cli alerts --open` 或上下文 §3 已有按政策算好的季末动作清单（金额/参考股数/债券现金目标）；**原样引用，不自己重算**，并注明“到再平衡日执行，不临时操作”。
5. **待确认提案**：`python -m app.cli proposal list --status pending` 看是否已有待确认提案；如与本期结论冲突，在报告「需要你决定的事」里指出，不要重复提同一条。
6. **全流程**：仍按 事实员 → 反方 → 判定员 的顺序（季度建议用独立上下文的子代理），最终必须 `python -m app.cli report submit <file>` 通过。

## 季度报告正文建议

在标准正文之外，「一句话摘要」里点明：上次状态 → 本次状态的变化、政策是否自洽、本季最需要用户决定的一件事。
