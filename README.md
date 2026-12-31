# AI 股票分析提示词回测与股票筛选系统

单体 Web 应用：管理提示词版本、批量生成 AI 报告、对交易信号做回测，按提示词比较「谁选出的买入更赚钱」。

## 用户路径

操作约定：表格「点行查看、勾选后在底部 / 表头操作」；每个功能只有一个入口（导入只在清单页；从报告建清单只用分析台的「筛选 → 保存为清单」）。涨跌色红涨绿跌。

1. **股票列表管理台**：导入股票、维护清单（可改名）；每只显示最近一份报告的信号 / 评分 / 30 日收益
2. **股票批量分析台**：选清单 + 提示词，批量出报告；失败/被停的可一键「重跑失败」；可两个提示词同一截止日对照；监视器可切换查看任意历史批次（导出、重跑失败）；报告可按批次筛选后存清单或导出
3. **收益回测台**：从报告库、股票清单或 CSV 勾选标的，跑组合回测
   - 权重：等权 / 评分加权 / **自定义仓位**（按初始资金百分比；合计不足 100% 留现金，超过按比例缩放；填 0 只列出不持有）
   - 净值曲线：**逐日计算**（回撤、期末值精确），画图时**按时间跨度自动抽稀**——半年内逐日、两年内每周、更长按月，买卖日与净值低点总会保留；也可手动选逐日/每周/每月；可切换「资金 / 收益率%」
   - 指标：组合收益、年化、基准收益、超额收益、最大回撤（及低点日期）、胜率、现金占比、最佳/最差个股
   - 行情：每只股票一次拉全段日线，进程内缓存 10 分钟 + **按日磁盘缓存**（`data/cache/history/`，同一天不重复访问外网；15:30 收盘后自动作废一次；`MARKET_DISK_CACHE=0` 关闭）
4. **我的持仓**：同花顺式个人持仓管理（记录、估值、买卖流水、好银证转账），**不做择时**
5. **提醒中心**：确定性规则提醒——季度再平衡日动作清单、单票权重超限、除权除息提示；配套**投资政策**（股/债目标、单票上限）和每只持仓的**逻辑档案**（为什么买 / 什么算逻辑破坏 / 目标价、权重）；顶栏 🔔 未读提醒

## 我的持仓（同花顺式 · 不做择时）

「我的持仓」是给个人记账用的，不是量化模块：不预测、不择时、不做均线 / RSI / 波动率 / 趋势判断；**核心仓不止盈、不止损**（自高点回撤只展示，不作为卖出信号）。

- 顶部汇总（人民币口径）：总资产 / 持仓市值 / 可用资金 / 持仓盈亏（及比例）/ 当日盈亏 / 仓位 / 未读提醒与下次再平衡日；
- 持仓明细（每只）：现价、涨跌幅、持仓股数、成本价、市值、持仓盈亏、盈亏比例、今日盈亏、占比、**持有期最高收盘价**、**自高点回撤**（只展示）、**K线** / 逻辑 / 买 / 卖 / 编辑 / 删除；`asset_class` 区分股票 / 债券；
- **K 线抽屉**（每行「K线」按钮）：纯 Canvas 自绘，日 K / 周 K，区间 3M / 6M / 1Y / 3Y / 全部，十字光标 + 信息行（开高低收/涨跌/量/距持有期最高）；只画蜡烛（红涨绿跌）、成交量、成本线（有成本时）、持有期最高价线、买卖点（来自交易记录）——**不画均线 / RSI 等指标**；接口 `GET /api/kline?code=&range=&period=day|week`（前复权 OHLCV，A 股/港股同源行情缓存），`app/services/kline.py`；
- **A 股 + 港股**：A 股 6 位代码；港股写 `02601.HK` / `hk02601`（统一存成 `02601.HK`，港币计价，市值按今日汇率、成本按入账时汇率折人民币，所以人民币盈亏含汇兑损益）。现价用腾讯实时行情（`qt.gtimg.cn`，A 股 + 港股一次批量 + `whHKDCNY` 汇率），取不到退回日线收盘；
- 价格用前复权日线（A 股新浪/腾讯前复权；港股新浪 `stock_hk_daily(adjust="qfq")`，除权除息不会造成假跌；持仓盈亏 =（现价 − 成本价）× 股数，已收现金分红未计入成本摊薄）；**成本价可留空**（只记股数，盈亏显示「—」）；
- **买入 / 卖出**：自动更新持仓与可用资金（买入摊薄成本含费用；卖出结转已实现盈亏、清仓删持仓），并记一条流水；费用留空按 A 股常见费率估算（佣金万 2.5 最低 5 元 + 过户费 0.001% 双边 + 卖出印花税 0.05%）；港股成交按港币计价，现金账户（人民币）按实时汇率折算；
- **银证转账**：转入 / 转出可用资金；「添加持仓」只记账不动现金；
- 模块：`app/services/codes.py`（代码/币种）、`quotes.py`（腾讯实时+汇率）、`valuation.py`（唯一估值出口 `ValuationService.snapshot`）、`holdings.py`（账本）、`alerts.py`（提醒）、`proposals.py`（提交门/提案/版本）、`app/cli.py`（agent 本地 CLI）；HTTP：`GET /api/holdings`、`POST /api/holdings`、`PATCH/DELETE /api/holdings/{id}`、`POST/GET /api/holdings/trades`、`PATCH /api/holdings/account`、`GET/PATCH /api/policy`、`GET /api/theses`、`PUT/DELETE /api/theses/{code}`、`GET /api/alerts`、`POST /api/alerts/evaluate`、`POST /api/alerts/{id}/read`、`POST /api/alerts/{id}/ack`、`GET /api/proposals`、`POST /api/proposals/{id}/accept|reject`、`GET /api/revisions`、`GET /api/analysis/pending`；表 `holdings` / `holding_trades` / `portfolio_account` / `portfolio_policy` / `theses` / `alert_events` / `proposals` / `strategy_revisions`；测试 `tests/test_holdings.py`、`tests/test_alerts.py`、`tests/test_proposals_cli.py`；
- 择时清理：送 AI 的行情摘要与结构化数据里**已去掉均线**（MA5/20/60/120/180、收盘相对均线偏离）；保留价格、区间收益、波动、回撤、量能。

## 提醒中心（确定性规则，不做指标提醒）

政策（`portfolio_policy`，单行）：股票目标 70% / 债券+现金 30%、单票上限 10%（或 目标权重×2 取高者）、季度最后一个交易日再平衡、除权除息提前 14 天。每只持仓可写**逻辑档案**（`theses`：买入理由、卖出条件、目标价、估值参考区间、目标权重）。第一版只有三条提醒（`alert_events`，`dedupe_key` 唯一约束防重复，状态 unread → read → acked）：

1. `rebalance`（P0）：每季度最后一个交易日（本地交易日历 `data/trade_calendar.csv`）→ 动作清单：每只当前权重 / 目标权重（等权或逻辑档案里的目标权重，按单票上限封顶）/ 当前市值 / 目标市值 / 差额 / 买卖方向 / A 股 100 股整数倍股数（港股估算股数）+ 债券/现金目标与当前；
2. `weight_cap`（P0）：单票实际权重 > max(单票上限, 上限倍数 × 目标权重) → 每季度每只一条；文案“到下一个再平衡日修剪，不临时操作”；
3. `ex_dividend`（P1）：本地分红事件表里未来 N 天内的除权除息日 → 每股派现/送转 + 红利税档位提示。

评估是幂等的且会保持一致：同一 `dedupe_key` 不重复新建；未处理的提醒在持仓/政策/逻辑档案变化后**刷新事实**（`updated`）；条件不再满足的 `weight_cap` **自动解除**（`acked / resolved`，之后同季再次超限会重新置为未读）；用户点过「已卖出 / 继续持有 / 忽略」的提醒不再改写。`POST /api/alerts/evaluate` 返回 `created / updated / resolved / candidates / today`。

不做：均线 / 动量 / RSI 等指标提醒、到价提醒（backlog）、公告抓取与 AI 解读（无可验证数据源，不做）、回撤止盈提醒（与核心仓不止盈冲突，已移除默认行为）。交易日历用 `scripts/fetch_calendar.py` 刷新（新浪 `tool_trade_date_hist_sina`，运行时只读本地 CSV）。

## 持仓分析（agent skill + 本地 CLI + 受控提案闭环；工具不调模型 API）

**算归程序，想归 agent**：提醒是确定性 Python 规则；“逻辑档案复核 / 季度复盘 / 公告解读”交给**你自己已有的 agent**（OpenCode / Codex / Claude Code 等，用你的订阅/登录态，工具里零密钥、零模型 API）；AI 输出只展示在「持仓分析」页，**不进提醒主链路、不自动改真源**。

1. **Skill（工作流）**：`.claude/skills/holdings-review/SKILL.md`（Claude Code / OpenCode 自动发现；Codex 及其他 agent 看项目根 `AGENTS.md` 指针）+ `references/report_schema.md` 与 `references/roles/{researcher,critic,judge,quarterly}.md`。两档流程：轻量（日常：事实员→反方→判定）与标准（季度/重大事件：可开独立上下文子代理多空辩论）；旧手册 `docs/agent_playbooks/holdings_review.md` 保留作参考；
2. **本地 CLI（给 agent 的结构化工具，JSON 输出，无新依赖）**：`python -m app.cli <命令>`（在 `Stock_analysis_subq/` 下）——
   `evaluate`（按实时行情评估提醒，等价界面「立即检查」）、`pending`（待分析任务清单：未处理提醒/临近再平衡日/缺逻辑档案/缺成本/缺复核/待确认提案/数据缺口）、`context --out`（导出 `data/analysis/context_YYYY-MM-DD.md/.json`）、`snapshot`、`thesis [--code]`（含最近变更历史）、`policy`、`alerts [--open]`、`dividends --days N`、`kline-stats --code`（前复权区间统计，无均线/RSI）、`report list|show`、`report submit <file>`、`proposal list`。读命令只读；写只发生在 `evaluate`（刷新提醒）与 `context` / `report submit`（写上下文/报告 + 提案入库 pending）；
3. **提交门（report submit）**：报告 front-matter v2 = `date / model / thesis_status`（必填，每只当前持仓全覆盖：`intact|watch|broken|unknown`）+ 可选 `task / proposals / sources`。`app/services/proposals.py::submit_report` 校验（日期/模型/状态全覆盖无未知代码/提案 kind·字段·范围/`rationale` 非空/`evidence` 非空/文件名须 `report_*.md`）通过才落盘 `data/analysis/report_*.md`（同报告重交替换旧 pending 提案、保留已处理）；不通过返回逐条 `errors`（退出码 1），agent 改完重交；
4. **受控提案闭环**：agent 想改逻辑档案/投资政策只能在 `proposals` 里提（`thesis_update` 仅当前持仓，`policy_update` 仅政策字段、`stock_target` 联动 `bond_target`）。「持仓分析」页顶部展示**待确认提案**（当前值 → 建议值 diff、理由、证据、来源报告）+「采纳并应用 / 拒绝」：采纳 → 写入真源（`AlertService.upsert_thesis/update_policy`，`source='agent'`）并记一条 `strategy_revisions` + 立即 `evaluate` 刷新提醒/再平衡清单；拒绝只记状态与可选理由。手动修改政策/逻辑档案同样写版本记录，逻辑档案弹窗可看「最近变更」；
5. **报告与任务展示**：「持仓分析」页左侧有**待分析任务**清单（`GET /api/analysis/pending`，不联网）与 Skill/CLI 用法；右侧报告列表 + `renderMarkdown` 渲染 + 每只持仓状态徽标 + 删除；持仓页显示「最近复核」；`GET /api/revisions?code=` 查策略版本历史。

新表：`proposals`（report_name/kind/code/changes/rationale/evidence/status pending|accepted|rejected/decided_at/decision_note）、`strategy_revisions`（target thesis|policy、code、changes、snapshot、source manual|agent、report_name、changed_at）。接口：`POST /api/analysis/context`、`GET /api/analysis/reports`、`GET/DELETE /api/analysis/reports/{name}`、`GET /api/analysis/pending`、`GET /api/proposals?status=`、`POST /api/proposals/{id}/accept`、`POST /api/proposals/{id}/reject`、`GET /api/revisions?code=&limit=`。实现：`app/services/holdings_analysis.py`、`app/services/proposals.py`、`app/cli.py`；测试 `tests/test_holdings_analysis.py`、`tests/test_proposals_cli.py`。用法示例：
- Claude Code / OpenCode：在 `Stock_analysis_subq/` 里直接说「用 holdings-review 做今天的持仓分析」；
- 任意 agent：把「持仓分析」页左侧提示词交给它，或让 agent 按 `SKILL.md` 先跑 `python -m app.cli evaluate` / `pending` / `context --out`，写报告后 `python -m app.cli report submit data/analysis/report_YYYY-MM-DD.md`。

## 选股评分（只读展示 agent 评分快照；不调模型 API）

「选股评分」tab（`#page-watchlist`，顶栏第 7 个 tab）用于查看价值清单口径的自选股 / 旧全市场 Top100 评分结果：

- **数据文件**：`data/watchlist/review_YYYY-MM-DD.json`（`APP_DATA_DIR/watchlist` 优先；只读展示，无数据库表）。本次内置 `data/watchlist/review_2026-12-30.json`（自选 26 个标的 + 旧榜 Top100 复核 + 合并 119 个标的 + 完整报告 Markdown）；由 agent 按 `a-share-value-screen` 价值清单口径（质量分 0–100、价值分 0–100、`agent总分 = 0.5×质量 + 0.5×价值`、判定 keep/watch/reject）生成后写入，原始 CSV/报告在 `a-share-value-screen/output/`。
- **四个子视图**：① 自选评分（A/H 对照卡 + 可排序/筛选/搜索的评分表，点行展开多头/空头/红旗/量化分）；② 旧榜 Top100 复核（旧分 + 刷新后的现价/PE/PB、榜单后涨跌、复核提示）；③ 合并排名（自选 26 + 旧榜不重复 93 = 119 个标的按 agent 总分排序，自评底纹）；④ 完整报告（`renderMarkdown` 渲染）。
- **交互**：标签切换、搜索（代码/名称/关键词）、分组或行业下拉、判定筛选、A/H 市场筛选、点击表头排序、点击行展开详情；筛选工具栏滚动时吸顶。空的 `data/watchlist/` 显示放置说明，不报错。
- **接口**：`GET /api/watchlist/reviews`（快照列表 + latest）、`GET /api/watchlist/reviews/{review_id}`（快照详情）；实现 `app/services/watchlist_review.py`；测试 `tests/test_watchlist_review.py`。
- **刷新方式**：agent 重新评分后把新的 `review_日期.json` 写入 `data/watchlist/`，页面右上角「刷新」即可；多个日期可在右上角下拉切换。
- **全市场刷新快照（`kind: "full_refresh"`）**：`data/watchlist/review_2026-12-30_full.json`（id `2026-12-30_full`，排在自选快照之前为默认最新）。页面按快照内容动态展示子视图：**Top100 严格版**（默认首个，含逆向思考/证伪信号/研报一致预期/外资股东/新闻风险/硬门槛/与粗筛对比）、**评分变化**（严格版 final − 粗筛 final：默认按 Δfinal 从低到高；摘要给平均 Δ、下调/上调/持平与判定迁移计数；表列粗筛→严格的判定/排名/质量价值 agent/final、证据等级、研报机构与严格版结论；点行展开评分拆解、严格版红旗与判词、粗筛原判词对照、逆向思考、空头/证伪、事后审计提示）、**完备性审计**（round_01 锁盘后补读 2025 年报 PDF + 研报正文的覆盖/风险提示/缺口；不改分）、**Top100（新）**（100 只，含本轮 agent 质量/价值分、量化分、final、评分来源“本轮重评/上轮agent沿用”、点行展开红旗/多空/池内排名）、**行业粗筛**（32 个申万一级行业）、**Top500（新）**（500 只）、**完整报告**。右上角下拉可在「全市场刷新」与「自选股评分（旧）」两个快照间切换。代码：`wlStrictTable / wlChangesTable / wlAuditTable / wlFullTop100Table / wlFullTop500Table / wlFullIndustriesTable / wlScoreSource / wlTabsFor`。

### 全市场刷新流水线（2026-12-30，按行业封顶）

规则：**全市场 5585 → 硬性剔除 1306 → 可投 4279 → 分行业量化粗筛（每行业前 12）→ 重点评审池 136（单行业 ≤8；量化前三 ∪ 上轮 Top100 ∪ 自选 A ∪ 预排名）→ 13 个行业分组 subagent 逐只读 deep 正文重评（136/136 覆盖）→ Top100（单行业 ≤6）/ Top500（单行业 ≤25）/ Top2000 宽档**。`final = 0.6×agent总分 + 0.4×量化总分`；未进池的老分析股沿用上轮 agent 分（页面标“上轮agent沿用”），未分析股按 0.8×量化分只进 Top2000。股息率改 TTM（FY2025 年度 + 2026 中期，`data/fhps_2026h1.csv`）。脚本（都在 `a-share-value-screen/scripts/`）：

| 脚本 | 作用 |
| --- | --- |
| `01_fetch_universe.py`（已有） | 刷新全市场代码/行情/业绩/分红/申万行业 |
| `12_full_refresh_quant.py` | 全市场量化刷新（TTM 股息）+ 分行业粗筛 `industry_summary.csv` / `industry_top_quant.csv` |
| `13_build_refresh_pool.py` | 构造 136 只重点评审池 + 13 份 briefs（`agents/refresh_2026-12-30/`） |
| `14_merge_refresh.py` | 校验 subagent JSONL、合并评分、行业封顶选 Top100/Top500/Top2000、对比上轮、生成报告 |
| `15_publish_refresh_ui.py` | 打包成工具 UI 快照 `data/watchlist/review_2026-12-30_full.json` |

产出目录 `a-share-value-screen/output/refresh_2026-12-30/`：`top100.csv` / `top500.csv` / `top2000.csv` / `final_all.csv` / `industry_summary_final.csv` / `industry_cap_trimmed.csv`（被行业上限挡掉的高分股 62 只）/ `agent_pool.csv` / `report.md` / `merge_meta.json`；上轮榜单已归档到 `output/archive_2026-12-17/`。约束：本工具**只展示结果、不调用模型 API**；评分是 agent 主观判断，仅供参考。

### Top100 严格版（盲评 → 锁盘 → 对比上一轮）

对粗筛 Top100 这 100 只再做一轮有证据的严格评审（不新增候选；不靠“直觉/旧分”）：

- **证据包**（`scripts/16_fetch_strict_evidence.py` → `evidence_all.json` / `evidence/*.json` / `evidence_summary.csv`）：deep 文本（2026Q3 财务/估值/十大股东/财务补充指标/180 日价格位置）、东财研报（近 6 个月研报数/机构数/评级分布/2026–2028 EPS 预测/最新报告清单/PDF 链接）、同花顺一致预期、东财新闻（10 条 + 风险关键词）、行业中位（原始指标，不含旧分）。
- **round_01 盲评时的缺口与后续补读**：round_01 评分时 CNINFO 年报全文接口（`stock_report_disclosure` / `stock_zh_a_disclosure_report_cninfo`）JSON 错，brief 明示“未读年报全文”；锁盘后已用 `scripts/19_fetch_strict_docs.py`（巨潮公告查询 + PDF 下载 + pypdf，`scripts/annual_parse.py` 统一解析）补读 **2025 年报 100/100（94 只全文 + 6 只摘要替代）**，并用 `scripts/20_strict_audit.py` 做完备性审计（**不改 round_01 分数/判定**）。仍存的缺口：北向逐日个股持仓止于 2024-08-16 → 外资口径用 2026Q3 十大股东中“香港中央结算/陆股通/QFII”；研报接口无目标价 → 用一致 EPS 与隐含 PE 替代；年报多数只抽取前 90 页（4 只到 170 页），未逐页精读附注；6 只因全文 PDF 扫描件/字体乱码改用摘要。
- **多轮纪律**：`round_01_2026-12-30` 打分是**盲评**（`scripts/17_build_strict_briefs.py` 生成的 brief 不含上一轮任何分数/排名/判定/结论）；10 个 subagent 按证据独立评分（必须写 `reverse_view` 逆向思考、`invalidation_signals` 证伪信号、`what_market_implies`、`research_summary`、`forecast_view`、`foreign_view`、`news_risks`、`other_considerations`、`key_assumption`）；`scripts/18_merge_strict.py` 校验 → 规则证据等级 A/B/C + 硬门槛（近6月研报机构<2 或无券商一致 EPS 预测 → 不得 keep；无研报 → C 级且 confidence≤0.5）→ **锁盘**（`locked.json` SHA-256）→ **锁盘后才**与上一轮粗筛 Top100 对比（`comparison_vs_prev.{json,md}`）→ 思考留档（`round_notes.md`、各批 `out/batch_*.jsonl`）。**下一轮必须：先盲评，再锁盘，再做与上一轮的比对；上一轮思考不得在打分前提供给评分 agent**。
- **产出**：`output/refresh_2026-12-30/strict_top100.csv`、`STRICT_TOP100_REPORT.md`（含 Top20 逆向思考精选、与粗筛差异）与 `strict/round_01_2026-12-30/` 全部留档；`scripts/15_publish_refresh_ui.py` 把 `strict_top100 / strict_summary / strict_report_markdown` 写入 `data/watchlist/review_2026-12-30_full.json`。UI「选股评分」全市场快照新增首个 tab **Top100 严格版**（证据等级徽标、研报机构数、2026E 预测 PE、外资%、严格质量/价值/agent/final、判定、较粗筛 Δfinal；点行展开：逆向思考、证伪信号、市场隐含、关键假设、研报/预测、外资股东、新闻风险、其他考虑、红旗、多空、与粗筛前后对比与硬门槛说明）。
- **完备性审计（round_01 锁盘后补读，不改分）**：`scripts/19_fetch_strict_docs.py` → `strict_docs/annual_{code}.json / research_{code}.json / annual_text/{code}.txt.gz / research_texts_all.json / deep_docs_summary.csv / deep_docs_log.json`；`scripts/20_strict_audit.py` → `strict_audit_2026-12-30.csv`、`STRICT_AUDIT_REPORT_2026-12-30.md`、`audit_meta.json`。覆盖：年报 **100/100**（全文 94：90 只前 90 页、4 只到 170 页；摘要替代 6：招商银行、中国海油、南京银行、天山铝业、新华保险、孚日股份；100 只审计意见均可抽取且为标准无保留）；研报正文 **82/100**（73 只 2 篇、9 只 1 篇、共 155 篇；0 篇的 18 只全部是近 6 月 0 研报覆盖的 C 级，不是抓取失败）；7 维证据平均覆盖 **6.57/7**；strict keep 26 只：**证据完整 22 / 有提示项 4（云铝股份供应商集中 80.5%、中国海油仅摘要、同力股份 OCF/归母 0.47、中国重汽 OCF/归母 0.34+前五客户 58.4%+风险章节未抽取）/ 需复核 0**。年报关键词自动命中因大量处于模板/否定语境，仅作线索不作为自动红旗。UI 新增 **完备性审计** tab（`wlAuditTable`：年报全文/摘要、审计意见、2025 主要会计数据、审计状态、提示项；点行展开审计意见摘录、分红方案、客户/供应商集中度、研发占比、风险原文、关键词线索样例、已读研报正文标题与摘录）。

## 网格 + 倍投 + 目标止盈（回测台新增策略）

在「4 回测台」参数区把 **策略** 选成「网格 + 倍投 + 目标止盈」，填好「买入日期」（建仓起始日，必填）与可选的「结束日期」即可：

- 每只股票以建仓日收盘价为锚，每跌 `网格间距%` 买下一层，每层金额按 `倍投倍数` 递增（1:2:4:8），单股成本不超过 `单股上限%`（占初始资金）；
- **永不割肉**：被套、浮盈不足都不卖；只有整体浮盈达到 `止盈阈值%`（默认 50%）才在当日最高价触及目标价时整笔止盈，止盈后可选 `reenter`（回落到卖出价重新开始）或 `retire`（不再买）；止盈阈值留空 = 永不止盈；
- 现金不足按层级深→浅、评分高→低 排队，100 股整手可部分成交；含佣金（最低 5 元）、印花税、过户费、滑点；
- 原有「固定持有期」组合回测、CSV 异步任务、自定义仓位等完全保留。

命令行（不经网页，直接复用同一套回测服务/行情缓存）：

```powershell
# 例：沪深300 成分 2022-01-04 起，资金 500 万，浮盈 50% 才止盈，止盈后以卖出价为锚重新开始
.\.venv\Scripts\python.exe scripts\grid_backtest.py --items ..\grid-martingale-sim\output\csi300_cons.csv `
    --start 2022-01-04 --end 2026-12-17 --capital 5000000 --grid-gap 0.05 --grid-levels 4 --mult 2 `
    --single-cap 0.05 --init-exposure 0.5 --max-exposure 0.95 --take-profit 0.5 --after-exit reenter --out out_csi300
# 永不止盈：--take-profit none
```

HTTP：`POST /api/backtests/grid/run`（`codes` 或 `line_items` + 平铺参数 / `grid_params`）；异步任务 `POST /api/backtests/run-csv/async` payload 加 `"strategy": "grid"` 与网格参数即可。实现见 `app/services/grid_strategy.py`、`BacktestService.run_grid_portfolio_backtest`；测试 `tests/test_grid_strategy.py`、`tests/test_grid_backtest_service.py`、`tests/test_grid_ui_contract.py`。

## 优等生策略 + 策略模板

- 回测台「策略」选「优等生（N 只等权 · 红利再投 · 长期持有）」：清单里的全部股票在买入日收盘等权建仓（可选单行业权重上限），**持有期内不换股**（除非开启再平衡）；**实际分红**在除权除息日按每股现金/送转入账（红利税按持有期），现金按**当时各持仓市值占比**再买入全部持仓；到期按收盘价盯市（不强制卖出，允许小数份额）。「结束日期」留空 = 买入日 + 持有年数（默认 10 年）。
- 可选规则（默认都关）：`stock_trailing_stop_pct`（个股自持有期最高收盘回撤 ≥ 该值 → 卖出该股，钱留现金）、`industry_cap`（单行业初始权重上限，如 0.15）、`rebalance_per_year`（1/2/4/12 次/年 等权再平衡）、`trailing_stop_pct`（组合级移动止盈）、`take_profit_pct`+`take_profit_fraction`（组合整体止盈）、`reinvest_target`（all_by_mv 默认 / same_stock / cash）。
- 「策略模板」下拉预置：网格+倍投·浮盈50%止盈、网格·轻仓等额版、网格·永不止盈、优等生·十年持有（实际分红按市值再投）、优等生·十年持有+季度再平衡。模板来自 `GET /api/backtests/presets`（`app/services/backtest_presets.py`），选中即自动填好策略和参数。
- HTTP：`POST /api/backtests/best-student/run`（`codes`/`line_items` + `hold_years` / `reinvest_target` / `stock_trailing_stop_pct` / `industry_cap` / `rebalance_per_year` 或 `best_student_params`）；异步任务 payload `"strategy": "best_student"`。
- CLI：`scripts/grid_backtest.py --strategy best_student --items 清单.csv --start 2016-01-04 --end 2025-12-31 --hold-years 10 [--stock-trailing-stop-pct 25%] [--industry-cap 15%] [--rebalance-per-year 4] --out out_dir`（输出 `reinvests.csv` / `stock_exits.csv`）。实现 `app/services/best_student.py`、`BacktestService.run_best_student_backtest`；测试 `tests/test_best_student.py`、`tests/test_dividends.py`。
- 性能：网格引擎改成 numpy 日期 `searchsorted` 对齐 + 持仓聚合增量维护，282 只 × 5 年回测约 20s → 6s（结果不变）。

## 分红口径（只有一个：实际分红）

- 行情是**前复权**价（已隐含分红再投），所以优等生引擎一律用 `data/dividends/dividend_events.csv`（东财分红送配，47,121 条 / 5,359 只，`scripts/fetch_dividends.py` 抓取）+ `app/services/dividends.py` 把前复权还原成不复权价，在除权除息日按**实际每股现金/送转**入账，红利税按持有期（≤30天 20%、≤1年 10%、>1年 0%），现金分红按 `reinvest_target` 再投。没有事件记录的股票 = 不分红。
- 旧的「假设股息率 / `dividend_yield` / `reinvest_per_year` / `dividend_mode` 开关」已从引擎、CLI、回测台、模板中**删除**（它只是没有分红数据时的临时兼容，且叠加在前复权价上会重复计分红）。
- 对账：`dividends.verify_reconstruction`；299 只沪深300 成分十年累计 |差| 中位 0.12pp、90 分位 0.84pp、最大 4.94pp。
- 行业映射：`data/stock_industry.csv`（code, industry；来自申万一级成分表），供 `industry_cap` 使用。

## 技术栈

- 后端：FastAPI + SQLAlchemy + SQLite
- 前端：服务端模板 + 原生 JavaScript + Chart.js
- 数据源：AkShare（日线用新浪/腾讯前复权、指数用新浪/腾讯，回测与送 AI 共用；送 AI 另用东财估值表、财务指标、十大股东）
- AI：OpenAI Python SDK（兼容 DeepSeek `base_url`）

## 目录结构

```text
app/
  main.py                 FastAPI 路由
  config.py               环境变量
  database.py             SQLite 初始化
  models.py               持久化模型
  schemas.py              请求体
  utils.py                解析、指标、占位符
  services/
    prompt_service.py     提示词版本
    stock_service.py      股票导入与清单
    market_service.py     回测用日线 / 基准指数（多源回退 + 进程内缓存）
    stock_think_info_fetcher.py  送 AI 的行情文本（按截止日取数，无未来信息）
    ai_provider.py        DeepSeek 兼容调用
    analysis_service.py   批量分析、停止、重跑
    backtest_service.py   回测计算（单报告、组合）
    holdings.py           我的持仓：费用估算、高点回撤止盈判断、买卖流水、账户快照
    portfolio_curve.py    组合净值逐日计算、按跨度抽稀、仓位归一、年化等纯函数
    csv_backtest.py       清单 CSV 解析与异步回测任务
    report_export.py      统一 CSV / 落盘
    prompt_stats.py       提示词成绩单
    prompt_templates.py   默认提示词
    batch_analysis_prescreen.py  送 AI 前初筛
  templates/index.html
  static/app.js
  static/styles.css
scripts/test_market_akshare_integration.py   外网冒烟（生产实际调用的全部 AkShare 接口）
```

## 运行方式

1. 创建虚拟环境并安装依赖

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

2. 复制环境变量模板

```powershell
Copy-Item .env.example .env
```

3. 编辑 `.env`

- 设置 `DEEPSEEK_API_KEY`（真实分析必填）
- 官方 DeepSeek 可保留 `DEEPSEEK_BASE_URL=https://api.deepseek.com`

4. 启动（按 `.env` 的 `APP_HOST` / `APP_PORT`，默认 127.0.0.1:8000；开发时加 `--reload`）

```powershell
python -m app --reload
```

也可以直接 `uvicorn app.main:app --reload --port 8000`（此时以命令行参数为准）。

5. 浏览器访问 `http://127.0.0.1:8000`

## 关键约束

- **无未来信息**：送 AI 的日线、估值取到 `analysis_cutoff`（默认当前时间）为止。截止日早于昨天（历史回放）时，财务指标只保留法定披露期限已过的报告期（一季报 4/30、半年报 8/31、三季报 10/31、年报次年 4/30），十大股东取披露期限已过的最近一期；被剔除的会写进数据正文的「警告」段。
- **送 AI 的日线**：以截止日为基准的前复权 OHLCV，就是截止日当天在看盘软件里看到的前复权。截止日价格等于当天实际收盘价，与估值表的市值、PE 同口径；截止日之前的分红送转已调整（涨跌幅、回撤、均线不会在除权日失真），截止日之后的分红不会混进历史价位。新浪当天还没更新时，用估值表收盘价补上最后几天；前复权完全拿不到时退回估值表实际收盘价（不复权、无成交量），并写进「警告」段。
- **回测价格**：个股用前复权日线（含分红送转，除权日不会被算成暴跌），买入价取截止日之后第一个交易日的**开盘价**，卖出取第 N 个交易日收盘价。新浪、腾讯都取不到时才退到东财收盘价（不复权）兜底。
- **自动回测**：新报告会创建 30/40/50 交易日任务，对照沪深 300；未来行情不足则保持 `pending`（6 小时后再试），拉行情失败也保持 `pending`（30 分钟后再试），不会因为一次断网判死。
- **批量停止**：设置 `stop_requested`；正在跑的单只不强制中断，后续股票不再处理。结束后「重跑失败」会把失败/已取消的报告按原提示词、原截止日重新排队。
- **成绩单**：买入 30 日收益给出均值、95% 置信半宽（±）和胜率；样本少时区间很宽，别只看均值排序。
- **成绩单口径不被覆盖**：自动 30/40/50 这几行只接受标准口径（截止日次一交易日开盘买入、对照沪深300）。组合回测或阅读器手动回测若指定了买入日或别的基准，结果照常显示但不写回这几行。
- **提示词版本**：一旦出过报告，版本号、模板和模型参数锁定（只能改名称、状态、启用），要改请在管理里「复制为新版本」。这样成绩单里每个版本对应的始终是同一套提示词。
- **提示词占位符**：`{symbol}` `{stock_code}` `{stock_name}` `{data_text}`（= `{latest_data}`）`{cutoff_date}`（分析截止日）。其它 `{名字}` 保存时直接拒绝（以前会被静默替换成空，`{data_txt}` 这种笔误等于不给模型数据）；模板不含 `{data_text}` 时保存成功但给出提醒。编辑器下方可点击插入。
- **分析截止时间**不能晚于今天（上海自然日）。
- **删除保护**：批量里排队/分析中的报告不能删（单删 409；批量删跳过并返回 `skipped_busy`），对应股票也不能删，避免批次计数永远凑不齐。
- 分析依赖有效 `DEEPSEEK_API_KEY`；未配置时顶栏会显示提示，调用分析接口会报错。

## 建议验收

1. 在「股票列表管理」粘贴导入：

```text
600519,贵州茅台
000858,五粮液
300750,宁德时代
```

2. 在提示词管理中确认默认 `v1.0.0`（或新建版本）
3. 在批量分析台选清单、跑一批，在报告列表查看结果
4. 按评分/信号保存为新清单，或导出 CSV
5. 在回测台勾选报告或导入 CSV，查看净值曲线

数据库、落盘目录与端口约定见 [docs/本地开发与数据库说明.md](docs/本地开发与数据库说明.md)。

## 自动化测试

```powershell
pip install -r requirements-dev.txt
pytest tests/ -q
```

测试不出网、不调 DeepSeek，每个用例写自己的临时目录（`APP_DATA_DIR`），不会碰 `data/`。
`tests/test_frontend_logic.py` 需要本机有 `node`（没有则自动跳过），用来核对前端与后端的解析/信号口径一致。

外网冒烟（会打 AkShare）：

```powershell
python scripts/test_market_akshare_integration.py --quick     # 回测行情 + 基准
python scripts/test_market_akshare_integration.py --fetcher   # 全部接口 + InfoFetcher 全链路
```
