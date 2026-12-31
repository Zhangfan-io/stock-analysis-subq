# 报告契约（front-matter v2）

工具通过报告前两行 `---` 之间的 JSON 解析状态和提案。**必须是单行合法 JSON**（不要注释、不要尾逗号、不要多行 JSON）。

```markdown
---
{"date": "2026-12-31", "model": "opencode-go/<模型名>", "task": "review", "thesis_status": {"601318": "watch", "601601": "intact", "02601.HK": "unknown", "02628.HK": "unknown"}, "proposals": [], "sources": [{"ref": "data/analysis/context_2026-12-31.md", "date": "2026-12-31"}]}
---
```

## 字段

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `date` | 是 | `YYYY-MM-DD`，与上下文 `date` 一致，也是默认报告文件名 `report_<date>.md` |
| `model` | 是 | 你的 agent/模型名（非空字符串） |
| `thesis_status` | 是 | `{代码: 状态}`，**当前每只持仓全覆盖**、不能含非持仓代码；状态只能是 `intact` / `watch` / `broken` / `unknown` |
| `task` | 否 | `review`（默认）/ `quarterly` / `alert_triage` |
| `proposals` | 否 | 提案数组，默认 `[]` |
| `sources` | 否 | 来源数组，可为空；每条建议 `{"ref": "...", "date": "YYYY-MM-DD"}` 或字符串 |

## thesis_status 取值

- `intact` 完好：没有出现与买入逻辑矛盾的新事实；
- `watch` 需观察：出现负面变化 / 关键数据缺失 / 接近卖出条件，但还没到逻辑破坏；
- `broken` 逻辑破坏：上下文或可靠原文明确满足逻辑档案的卖出条件；
- `unknown` 未知：没有逻辑档案，或材料不足（必须写清缺什么）。

## proposals（提案）

agent 不能直接改真源。提案在 `report submit` 时入库为 `pending`，由用户在「持仓分析」页看 diff 后采纳/拒绝；采纳时才写库（同时写一条策略版本记录）并立即重算提醒。

### thesis_update

```json
{
  "kind": "thesis_update",
  "code": "601318",
  "changes": {"sell_conditions": "如果……则逻辑破坏", "target_weight": 0.15},
  "rationale": "为什么建议这么改",
  "evidence": ["context_2026-12-31.md §4", "中国平安 2026 三季报（2026-10-xx，链接）"]
}
```

- `code` 必须是当前持仓代码（会自动归一化，如 `sh601318` → `601318`）。
- `changes` 非空对象，允许字段：`buy_reason`、`sell_conditions`、`target_price`（>0）、`valuation_range`、`target_weight`（(0,1] 小数，占总资产比例）。未知字段会被拒。

### policy_update

```json
{
  "kind": "policy_update",
  "changes": {"single_stock_cap": 0.15},
  "rationale": "……",
  "evidence": ["……"]
}
```

- 不带 `code`。`changes` 允许字段：`stock_target`（(0,1)）、`single_stock_cap`（(0,1]）、`single_stock_cap_multiple`（1~10）、`ex_dividend_lookahead_days`（1~60 整数）。`stock_target` 改动会联动 `bond_target = 1 - stock_target`。

### 校验规则（report submit 会逐条返回错误）

1. front-matter 存在且为合法 JSON；
2. `date` 格式、`model` 非空；
3. `thesis_status` 覆盖全部当前持仓，无未知代码，值合法；
4. 每条 proposal：`kind` 合法、`changes` 非空且字段合法、`rationale` 非空、`evidence` 非空数组；`thesis_update` 的 `code` 必须是当前持仓；
5. 目标报告文件名安全（只允许 `report_*.md`）；
6. 通过才写 `data/analysis/<name>` 并把提案入库；同一报告重交会**替换旧的 pending 提案**（已采纳/已拒绝的保留）。

## 正文范例

```markdown
# 持仓分析报告 · 2026-12-31

## 一句话摘要
（3 行以内：整体逻辑状态、最需要注意的 1–2 件事、数据缺口）

## 逐只持仓
### 601318 中国平安 · 逻辑状态：需观察（watch）
- 逻辑档案要点：……
- 支持证据：……（出处）
- 反方证据：……（出处）
- 估值视角：……（或「无估值数据，不做判断」）
- 置信度：中 —— 理由……

## 按政策的动作（来自再平衡清单）
- 仅引用上下文第 3 节的金额/股数/目标权重；不是再平衡日就写“未到再平衡日，不操作”。

## 需要你决定的事
- ……

## 数据缺口与来源
- 数据缺口：……
- 来源：上下文 context_2026-12-31.md（2026-12-31）；外部资料列出来源与日期。

> 本报告由 AI 按个人规则整理，仅供参考，不构成投资建议；决策与交易由本人负责。
```
