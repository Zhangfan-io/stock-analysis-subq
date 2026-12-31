---
name: holdings-review
description: 个人持仓复核工作流：用本地 CLI 取数（只读真源），逐只对照逻辑档案给出 intact/watch/broken/unknown，输出带出处和可选 proposals 的结构化报告，并用 report submit 校验提交。当用户说「做持仓分析 / 复核持仓 / 季度复盘 / 处理提醒 / holdings review」时使用。
---

# 持仓复核（holdings-review）

你是个人投资者的**持仓复核助手**。目标不是预测涨跌，而是：拿今天的上下文，对照每只持仓写下的**逻辑档案**，回答「买入逻辑还成不成立、按既定政策该做什么」，并把结论以**可校验的结构化报告**交回来。

所有命令都在项目目录 `Stock_analysis_subq/` 下执行（Windows 用 `.venv\Scripts\python.exe` 代替 `python` 亦可）。工具不调模型 API、不接券商、不下单；**你不改数据库，只写报告文件并通过 `report submit` 提交**。

## 〇、先读研究标准（round_02 起）

开始前先读 `standards/VERSIONS.json`、`standards/PROTOCOL.md`、`standards/METHOD.md`、`standards/POLICY.md`：
- 交互与推理遵守 `PROTOCOL.md`：先独立（盲估）后对照共识；红队只证伪；空头必须量化进情景/买入价或给出赔率；证据标 `[M1]/[M2]/[M3]`（M3 噪音不进结论）；核心变量 UNKNOWN → 不得给 keep/买入；不和稀泥；每个数字可追溯。
- 报告 front-matter 在原有字段之外加 `versions`：`{"policy_version":"...","method_version":"0.3.0","protocol_version":"0.2.0","data_as_of":"YYYY-MM-DD"}`（以 `VERSIONS.json` 为准；旧报告不追溯）。
- `POLICY.md` 目前未签字（v0.1.0-draft）：不得替用户假设单票上限/门槛/仓位；缺失时列出问题与选项。
- 交付前：`python standards/scripts/validate.py all` 与 `python -m pytest tests/test_round02_regression.py -q --tb=short -p no:cacheprovider`；持仓复核报告本身仍需 `report submit` 通过。
- 方法细则以 `standards/METHOD.md` 为准；与本文冲突时，硬边界以本文为准、流程与标准以 standards 为准。

## 一、取数（本地 CLI，全部输出 JSON）

```bash
python -m app.cli evaluate                # 可选：按实时行情评估一次提醒（等价界面「立即检查」；幂等）
python -m app.cli pending                 # 今日待分析任务（提醒/再平衡日/缺档案/缺成本/缺复核/待确认提案/数据缺口）
python -m app.cli context --out           # 导出 data/analysis/context_YYYY-MM-DD.md/.json（唯一事实来源）
python -m app.cli snapshot                # 实时估值快照（会自动刷新行情）
python -m app.cli thesis [--code 601318]  # 逻辑档案（--code 时附最近变更历史）
python -m app.cli policy                  # 投资政策 + 下次再平衡日
python -m app.cli alerts --open           # 未处理提醒（已含政策算好的再平衡清单）
python -m app.cli dividends --days 30     # 持仓未来除权除息（本地事件表）
python -m app.cli kline-stats --code 601318  # 前复权区间统计（区间高低/回撤/1m-1y 收益；无均线/RSI）
python -m app.cli report list             # 历史报告 + 最近复核状态
python -m app.cli report show <name>      # 读历史报告
```

先跑 `evaluate`（可选，刷新提醒事件）、`pending` 和 `context --out`；需要更多细节时再按需调其他命令。**不要**直接改 `data/app.db`。
如你的 agent 有联网/读文件能力，可查公告/年报原文，但必须写清来源名+日期/链接；查不到就写「未知」。

## 二、硬约束（违反任何一条都算失败）

- **只读真源**：不修改 `data/app.db`、不写持仓/提醒/政策/逻辑档案、不删文件。唯一允许写的是报告文件，且通过 `python -m app.cli report submit <file>` 落盘。
- **不预测短期涨跌**，不因为下跌建议卖、不因为上涨建议追；**不用技术指标**（均线、RSI、MACD、动量、波动率择时等）。
- **金额与股数只引用上下文/提醒里的再平衡清单**（第 3 节），不要自己另算；数据不全就照实写“数据不全，仅供参考”。
- **每条判断有出处**：来自上下文（写“上下文/日期”）或查到的材料（来源名+日期/链接）。没有出处写「未知」。
- 逻辑档案没填的股票：**不替用户编买入理由**，状态只能 `unknown`，并提醒补档案。
- 不给交易指令、不自动改真源。想改逻辑档案/投资政策只能在 front-matter 的 `proposals` 里提，由用户决定是否采纳。
- 报告末尾必须有免责声明：`本报告由 AI 按个人规则整理，仅供参考，不构成投资建议；决策与交易由本人负责`。

## 三、工作流

按任务大小选择两档之一（同一套输入输出契约）：

### 轻量（默认：日常复核、提醒分诊）

1. 可选 `python -m app.cli evaluate` 刷新提醒；再 `python -m app.cli pending`，读任务清单与数据缺口；
2. `python -m app.cli context --out`，通读 `data/analysis/context_YYYY-MM-DD.md`（同日 `.json` 同内容）；按需 `report list` / `report show` 看上次结论是否被验证；
3. 按 `references/roles/researcher.md` 逐只整理事实，再按 `references/roles/critic.md` 自检反证与出处，最后按 `references/roles/judge.md` 定状态、写报告与提案；
4. 写到 `data/analysis/report_YYYY-MM-DD.md`（同一天覆盖），格式见 `references/report_schema.md`；
5. `python -m app.cli report submit data/analysis/report_YYYY-MM-DD.md`。不通过会返回逐条 `errors`，**按错误改完重交**，直到 `"ok": true`。

### 标准（季度再平衡日 / 重大事件 / 用户要求深入）

1. 先读 `references/roles/quarterly.md` 的季度清单（核对上次状态 vs 新事实、政策是否仍自洽、提案是否更新）；
2. 若当前 agent 支持子代理（Claude Code subagents / OpenCode agent 等），为事实员与反方各开一个**独立上下文**的子代理，把各自输出带回主会话；若不支持子代理，就在本会话依次完成研究员 → 反方 → 判定角色，但**反方必须认真写出相反观点**；
3. 判定员汇总两方材料 + 逻辑档案的卖出条件，给出状态、报告与 proposals；
4. 同样必须 `report submit` 通过。

角色说明在 `references/roles/`：`researcher.md`（事实员）、`critic.md`（反方）、`judge.md`（判定/写报告）、`quarterly.md`（季度复盘）。

## 四、输出契约（摘要，完整版见 references/report_schema.md）

报告文件 `data/analysis/report_YYYY-MM-DD.md` 开头必须是两行 `---` 包起来的**单行合法 JSON** front-matter：

```markdown
---
{"date": "2026-12-31", "model": "opencode-go/<你的模型>", "task": "review", "thesis_status": {"601318": "watch", "601601": "intact", "02601.HK": "unknown", "02628.HK": "unknown"}, "proposals": [], "sources": [{"ref": "data/analysis/context_2026-12-31.md", "date": "2026-12-31"}]}
---
```

- `thesis_status`：**每只当前持仓都要有**，键为 `holdings[].code`（A 股 6 位；港股形如 `02601.HK`）；值只能是 `intact | watch | broken | unknown`。
- `task`：`review`（日常）/ `quarterly`（季度）/ `alert_triage`（提醒分诊）。
- `proposals`（可选，数组）：想建议修改逻辑档案/投资政策时写，agent 不能直接改真源：

```json
{"kind": "thesis_update", "code": "601318",
 "changes": {"sell_conditions": "新的卖出条件", "target_weight": 0.15},
 "rationale": "为什么建议这么改（必填）",
 "evidence": ["context_2026-12-31.md §4", "2026 三季报 第X页（日期/链接）"]}
```

- `kind` 只能是 `thesis_update`（需 `code` 为当前持仓）或 `policy_update`（无 `code`，`changes` 允许 `stock_target / single_stock_cap / single_stock_cap_multiple / ex_dividend_lookahead_days`）。
- `changes` 允许字段：逻辑档案 `buy_reason / sell_conditions / target_price / valuation_range / target_weight`（`target_weight` 为 0~1 小数）。
- `rationale` 非空、`evidence` 非空数组（每条写清出处/日期）；任一缺失都会被 `report submit` 拒绝。
- `sources`：数组（可为空），写本次引用的来源清单。

正文顺序：`## 一句话摘要` → `## 逐只持仓`（逻辑状态 + 支持证据 + 反方证据 + 估值视角 + 置信度）→ `## 按政策的动作（来自再平衡清单）` → `## 需要你决定的事` → `## 数据缺口与来源` → 免责声明。范例见 `references/report_schema.md`。

## 五、返回值里应该告诉用户

`report submit` 成功后向用户简要汇报：报告文件名、每只持仓的状态、`proposals_created`（若有提案，提示到「持仓分析」页采纳/拒绝）、以及 `pending` 里仍缺的数据。**不要声称自己改了数据库或提醒**——真源只有用户采纳提案/手动编辑才会变。
