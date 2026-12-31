# AGENTS.md（给 Codex / 其他 coding agent）

本仓库是一个**本地个人持仓管理工具**（FastAPI + SQLite + 原生 JS），定位是个人持仓管理与复核，**不是量化实盘**：
不接券商、不下单、不碰资金；工具本身不调用任何模型 API、不保存 API key。

## 持仓复核工作流（holdings-review skill）

若用户要求「做持仓分析 / 复核持仓 / 季度复盘 / 处理提醒」：

1. 阅读 `.claude/skills/holdings-review/SKILL.md`（完整流程、硬约束、输出契约），以及其 `references/` 下的 `report_schema.md` 与 `roles/*.md`（Claude Code / OpenCode 会自动发现该 skill；Codex 请直接按文件执行）。
2. 在 `Stock_analysis_subq/` 目录下用本地 CLI 取数（全部输出 JSON，不调模型 API）：
   - `python -m app.cli evaluate` 按实时行情评估一次提醒（可选，幂等）
   - `python -m app.cli pending` 待分析任务
   - `python -m app.cli context --out` 导出 `data/analysis/context_YYYY-MM-DD.md/.json`（唯一事实来源）
   - `python -m app.cli snapshot | thesis [--code C] | policy | alerts --open | dividends --days 30 | kline-stats --code C | report list|show`
3. 写报告到 `data/analysis/report_YYYY-MM-DD.md`（两行 `---` 包单行 JSON front-matter：`date/model/thesis_status` 必填，`task/proposals/sources` 可选；**round_02 起再加 `versions` 对象**：`policy_version / method_version / protocol_version / data_as_of`，见 `standards/schemas/report_frontmatter.schema.json`；旧报告不追溯）。
4. **必须**执行 `python -m app.cli report submit data/analysis/report_YYYY-MM-DD.md` 校验；有 `errors` 就改完重交，直到 `"ok": true`。

## 研究标准（`standards/`，round_02 起）

任何分析/研究任务（持仓复核、选股、决策卡、复盘）开始前，先读并遵守 `standards/`：

1. `standards/VERSIONS.json`：当前生效版本。`POLICY.md` 目前是 **v0.1.0-draft（未签字）**——未签字前的门槛/仓位只是临时口径，不得当作你的政策；**AI 不得替用户改 POLICY**。
2. `standards/PROTOCOL.md`：与 agent 交互的原则（先独立后对照、红队只证伪、空头必须改变结论或给赔率、禁止和稀泥、UNKNOWN 合法且可阻断、数字可追溯）。
3. `standards/METHOD.md`：证据 S1–S4、论据 M1/M2/M3、一票否决、决策卡 0–7 段（动作/买入价/概率加权回报/证伪）、行业指标、数据口径、流程。**结论按决策卡输出，不再输出跨行业一位小数总榜。**
4. `standards/README.md`：版本管理（轮前冻结、轮中不改、changelog + 回归、轮次 manifest 带版本/哈希）。
5. 交付前校验：`python standards/scripts/validate.py all` + `python -m pytest tests/test_round02_regression.py -q --tb=short -p no:cacheprovider`（5 个 xfail = 已知待修代码/数据 bug，见 METHOD §10 backlog）。
6. 试点样例：`a-share-value-screen/output/round_02_pilot_2026-12-30/`（组合风险报告 + 三张决策卡 + 预测账本 + 方法草案）。

## 硬边界

- **只读真源**：不修改 `data/app.db`，不直接改持仓 / 投资政策 / 逻辑档案 / 提醒。想改只能写进报告的 `proposals`，由用户在界面采纳或拒绝。
- 唯一允许写的文件是报告文件（通过 `report submit` 落盘）；`context --out` 写上下文文件。
- 不预测短期涨跌；不用技术指标（均线/RSI/MACD/动量/波动率择时）；不因为回撤建议止盈止损。
- 金额与股数只引用上下文/提醒里的再平衡清单，不自己另算；不给交易指令。
- 每条判断带出处（上下文/日期或公开原文+日期）；缺失写「未知」，不编造。
- AI 输出只在「持仓分析」页展示，**不进提醒主链路**；工具本身不自动采纳提案、不调用模型。

## 项目速览（开发时参考）

- 后端：`app/main.py`（FastAPI 路由）、`app/services/`（`valuation.py` 唯一估值出口、`holdings.py` 账本、`alerts.py` 政策/逻辑档案/提醒、`holdings_analysis.py` 上下文与报告、`proposals.py` 提交门/提案/版本、`kline.py`、`quotes.py`、`codes.py`）、`app/cli.py`、`app/models.py`。
- 前端：`app/templates/index.html`、`app/static/app.js` + `app/static/redesign.js`（V2 层：分析 / 持仓 / 复盘 + 设置）、`app/static/styles.css` + `app/static/redesign.css`。旧 7-tab 页面 DOM（lists / analysis / backtest / holdings / alerts / review / watchlist）保留在 `index.html` 中，由 V2 样式隐藏并复用其弹窗 / 回测 / K 线等实现，不要删除或改动。
- 数据：`data/app.db`（生产库）、`data/analysis/`（上下文与报告）、`data/watchlist/`（选股评分快照）、`data/tasks/`（分析任务）、`data/preset_lists/`（预设清单）、`data/trade_calendar.csv`、`data/dividends/dividend_events.csv`。
- 测试：`Stock_analysis_subq/.venv/Scripts/python.exe -m pytest <files> -q --tb=short -p no:cacheprovider`（测试通过 `APP_DATA_DIR` 隔离，不写项目 `data/`；依赖同级目录 `../a-share-value-screen` 的用例在目录缺失时自动跳过）。
- 本地开发说明：`docs/本地开发与数据库说明.md`；旧手册 `docs/agent_playbooks/holdings_review.md`（`holdings_analysis.py::PLAYBOOK_REL`、提示词与测试仍引用，保留）。
- 回测台（lists/analysis/backtest 相关旧功能）不要改动；提醒规则只有确定性三条：rebalance / weight_cap / ex_dividend。
