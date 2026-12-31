# AI Stock Lab — 个人持仓管理与复核工作台

本地单机 Web 应用（FastAPI + SQLite + 原生 JS）：记录个人持仓与交易、按确定性规则提醒、按研究标准做持仓复核与选股研究。**不接券商、不下单、不碰资金**。

> 定位是个人记账与复核工具，不是量化实盘，也不构成投资建议。
> 持仓复核、研究标准、本地 CLI、选股快照、分析任务都不调用模型 API、不保存 API key：分析由你自己已有的 agent（OpenCode / Codex / Claude Code 等）完成，结果只读展示，想改真源必须由你在界面确认。
> 「个股批量分析」默认也由**本机 OpenCode CLI** 驱动（`ANALYSIS_PROVIDER=opencode`，复用你已登录的 OpenCode，无需 API key）；旧的 DeepSeek 直连仍可切换（`ANALYSIS_PROVIDER=deepseek` + `DEEPSEEK_API_KEY`）。

## 界面总览（V2）

顶栏主导航 **分析 / 持仓 / 复盘**，右侧是提醒铃铛与**设置**。

| 区域 | 内容 |
| --- | --- |
| 分析 | 左侧股票清单（全部 / 系统预设只读 / 我的清单）；工具栏「规则 / 对照规则 / 分析截止 / 对照分析 / 批量分析」；下方 `分析报告 / 批量任务 / 规则成绩单`；顶部子标签 `个股分析 / 报告`（报告内含 `选股快照 / 分析任务`） |
| 持仓 | 汇总条（总资产 / 持仓市值 / 可用资金 / 持仓盈亏 / 今日盈亏）；持仓表（点行展开：K线、编辑持仓、逻辑档案、卖出、删除、个股档案）；**持仓分析**卡片（最近报告、待确认提案、待办、历史报告、上下文；导出上下文 / 复制给 Agent 的提示词 / 阅读全文）；**提醒**卡片；交易记录 |
| 复盘 | 回测台：报告库 / 股票清单 / CSV 三类来源；固定持有期、网格+倍投、优等生策略与策略模板；净值曲线与组合指标 |
| 设置 | 投资政策 / 标准与版本 / 规则 / 上下文 / 数据与缓存 |

> 旧版 7-tab 页面（lists / analysis / backtest / holdings / alerts / review / watchlist）保留在 `app/templates/index.html` 的 DOM 中：V2 用样式隐藏它们，并复用其中的弹窗、`#page-backtest`、K 线抽屉等实现；测试也锁定了这些契约，开发时不要直接删。

### 分析

- **股票清单**：导入（CSV / TXT / Excel 文件或粘贴文本）、新建、改名、删除、导出 CSV、加入/移出清单；系统预设清单（沪深300 / 上证50 / 上证180 / 中证红利 / 红利低波100 / 基金重仓）只读，可复制为「我的清单」。
- **规则（原提示词）**：把提示词统一叫「规则」——标准规则锁定（可克隆），自建规则在规则编辑器中新建 / 克隆 / 归档 / 删除；「规则成绩单」按标准回测口径（买入信号、基准沪深300）统计。
  - **用途（purpose）**：**回测用**（默认；只用输入数据 + 固定输出合同，版本冻结，可做批量分析与成绩单）、**当下用**（外部 agent 研究流程，可联网 / 工具 / 多步，不进成绩单）、**通用**（both）。批量分析的「规则 / 对照规则」下拉只列回测用与通用规则；用途为当下用的规则调用 `/api/analyze/batch` 会被拒绝；已有报告的规则用途同样锁定。选股 / 持仓流程规则固定为当下用。
  - **对照分析**：同一批股票 + 同一截止日，用主规则 + 对照规则各跑一个批量任务（调用量 ×2）；分析报告表新增「**对照分**」列，直接显示同股票 / 同分析截止日其他规则的得分与信号；打开报告阅读器顶部也有「同日其他规则得分（对照）」条。不另做独立并排对比页。
  - **自动回测档位**：30 / 60 / 120 / 250 / 500 交易日（≈1.5 月 / 3 月 / 6 月 / 1 年 / 2 年，稀疏采样不逐日）；买入为分析截止日次一交易日开盘价。
  - **卖出价三口径**（每档都算）：**到期收盘**（主口径：排序 / 胜率 / 95% 半宽用它）、**区间均价**（窗口内每日收盘价等权平均，等价每天卖 1/N）、**区间最高**（窗口内日线最高价，事后理论上限，仅参考、不参与主排序）。成绩单顶部可切换口径查看 30/60/120/250/500 五档买入均值；「区间最高」不是可交易收益。
  - 成绩单只统计标准口径的自动回测；手动用自定义买入日 / 基准 / 非到期收盘口径的回测不会覆盖它。
- **批量分析**：勾选股票后按所选规则 + 截止日排队生成报告；运行中可查看进度 / 停止；结束后可重跑失败、导出结果 CSV。默认由**本机 OpenCode CLI** 执行每只股票（`opencode run --format json --archived --file task.md`，独立临时工作目录，只取最终报告文本；可用 `OPENCODE_BIN` / `OPENCODE_MODEL` / `OPENCODE_AGENT` / `ANALYSIS_AGENT_TIMEOUT_SECONDS` 覆盖）；也可在 `.env` 设 `ANALYSIS_PROVIDER=deepseek` 走旧 DeepSeek 直连（需要 `DEEPSEEK_API_KEY`）。当前引擎不可用时界面顶部会提示。
- **报告 › 选股快照**：只读展示 `data/watchlist/review_*.json`。两个快照：全市场刷新（`第 1 轮 · 严格版` / `第 1 轮 · 初筛`）与自选股评分（`自选评分 · 26` / `旧榜 Top100 复核` / `合并排名 · 119`）；支持判定筛选、行业筛选、A/H 市场筛选、搜索、排序、点行展开明细、`个股 / 行业 / A/H 对照` 视图与「报告原文」阅读器。无快照文件时显示空状态提示，不报错。
- **报告 › 分析任务**：行业先判任务——按清单 + 申万行业生成分组计划（每行业 1 个「行业选优」对话；入选行业最多 2 个「个股判定」对话，每对话默认 2 只、上限 3 只；可用流程预设 `industry_first` / `industry_all`）。工具不调用模型：新建任务后把计划交给外部 agent 执行，结果通过 `python -m app.cli task show/submit` 提交，校验通过即锁定；锁定后的任务可查看行业视图 / 全部标的 / 判定对话，并两两机械对比（跳过/未判定不算 0 分）。
- **个股档案抽屉**：点股票/报告行打开，汇总该股的决策卡、清单、持仓、提醒、复核状态、选股快照版本记录与历史报告。

### 持仓

- **同花顺式个人记账，不做择时**：不预测、不择时；不提供均线 / RSI / 波动率 / 趋势信号；核心仓不止盈、不止损，自高点回撤只展示。
- **A 股 + 港股**：A 股 6 位代码；港股写 `02601.HK` / `hk02601`（统一存成 `02601.HK`，港币计价；市值按今日汇率折人民币，成本按入账时汇率折人民币，盈亏含汇兑损益）。现价用腾讯实时行情（A 股 + 港股一次批量 + `whHKDCNY` 汇率），取不到退回日线收盘。
- **价格口径**：前复权日线（A 股新浪 / 腾讯前复权；港股新浪 `stock_hk_daily(adjust="qfq")`）；**成本价可留空**（只记股数，盈亏显示「—」）；已收现金分红未计入成本摊薄。
- **买入 / 卖出**：自动更新持仓与可用资金（买入摊薄成本含费用；卖出结转已实现盈亏、清仓删持仓）并记流水；费用留空按 A 股常见费率估算（佣金万 2.5 最低 5 元 + 过户费 0.001% 双边 + 卖出印花税 0.05%）；港股成交按港币计价，现金账户按实时汇率折算。
- **银证转账**：转入 / 转出可用资金；「添加持仓」只记账不动现金。
- **K 线抽屉**：纯 Canvas 自绘，日 K / 周 K，区间 3M / 6M / 1Y / 3Y / 全部，十字光标 + 信息行；只画蜡烛（红涨绿跌）、成交量、成本线、持有期最高价线、买卖点——**不画均线 / RSI 等指标**。
- **提醒（确定性三条，全部本地可算、无 AI）**：
  1. `rebalance`（P0）：每季度最后一个交易日（本地交易日历 `data/trade_calendar.csv`）→ 再平衡动作清单（当前 / 目标权重、市值、差额、方向、A 股 100 股整数倍股数 / 港股估算、债券现金目标）；
  2. `weight_cap`（P0）：单票实际权重 > max(单票上限, 上限倍数 × 目标权重) → 提示到下一个再平衡日修剪，不临时操作；
  3. `ex_dividend`（P1）：本地分红事件表里未来 N 天内的除权除息日 → 派现 / 送转 + 红利税档位提示。
  评估幂等（`dedupe_key` 防重复）；未处理提醒会在持仓 / 政策 / 逻辑档案变化后刷新事实，条件不再满足的 `weight_cap` 自动解除；用户点过「已卖出 / 继续持有 / 忽略」的不再改写。提醒页面支持全部 / 未读 / 待处理筛选与「立即检查」。
- **投资政策**（`portfolio_policy`，单行）：股票目标 / 债券+现金目标（联动 100 − 股票）、单票上限、单票上限倍数、除权除息提醒提前天数。每只持仓可写**逻辑档案**（`theses`：买入理由、卖出条件、估值参考区间、目标价、目标权重）；手动修改与 agent 采纳都会写 `strategy_revisions` 版本记录。

### 持仓分析（agent 工作流 + 本地 CLI + 受控提案闭环）

**算归程序，想归 agent**：AI 输出只展示在「持仓」页的持仓分析卡片，不进提醒主链路、不自动改真源。

1. **Skill**：`.claude/skills/holdings-review/SKILL.md` + `references/report_schema.md` 与 `references/roles/{researcher,critic,judge,quarterly}.md`（Claude Code / OpenCode 自动发现；Codex 等按根目录 `AGENTS.md` 指针执行）。旧手册 `docs/agent_playbooks/holdings_review.md` 仍被 `holdings_analysis.py::PLAYBOOK_REL`、上下文提示词与测试引用，保留。
2. **本地 CLI**：`python -m app.cli <命令>`（所有命令输出 JSON，详见 `python -m app.cli -h`）：

   | 命令 | 作用 |
   | --- | --- |
   | `evaluate` | 按实时行情评估一次提醒（等价界面「立即检查」，幂等） |
   | `pending` | 待分析任务清单（未处理提醒 / 再平衡日 / 缺档案、成本、复核 / 待确认提案 / 数据缺口） |
   | `snapshot` | 当前估值快照（实时行情；持仓、权重、回撤、汇率、数据缺口） |
   | `thesis [--code C]` / `policy` / `alerts [--open]` / `dividends [--days N]` | 逻辑档案（含变更历史） / 投资政策 + 下次再平衡日 / 提醒 / 未来除权除息 |
   | `kline-stats --code C` | 前复权日线区间统计（无均线 / RSI） |
   | `context [--out]` | 导出今日上下文 `data/analysis/context_YYYY-MM-DD.md/.json`（唯一事实来源） |
   | `report list \| show NAME \| submit FILE` | 报告列表与最近复核状态 / 读报告 / **提交门**：校验通过才落盘并把提案入库 pending |
   | `proposal list [--status ...]` | 提案列表（采纳 / 拒绝只由用户在界面决定） |
   | `task list \| show ID \| submit FILE` | 行业先判任务：查看 / 校验并锁定结果文件 |

3. **提交门（report submit）**：报告 front-matter = `date / model / thesis_status`（必填，每只当前持仓全覆盖：`intact|watch|broken|unknown`）+ 可选 `task / proposals / sources`；round_02 起加 `versions` 对象（`policy_version / method_version / protocol_version / data_as_of`，见 `standards/schemas/report_frontmatter.schema.json`；旧报告不追溯）。校验文件名、日期、模型、状态全覆盖、提案字段与证据；不通过返回逐条 `errors`（退出码 1）。
4. **受控提案**：agent 想改逻辑档案 / 投资政策只能在 `proposals` 里提（`thesis_update` 仅当前持仓，`policy_update` 仅政策字段）。持仓分析卡片展示待确认提案与 diff，你点「采纳并应用」才写入真源并记录版本、刷新提醒；「拒绝」只改状态。
5. **报告与上下文**：上下文是「输入事实」，规则是「分析方法」，报告是输出；历史上下文只读保留、不提供手改；持仓分析支持查看最近报告 / 阅读全文 / 历史报告列表 / 删除报告 / 待办清单。

### 复盘（回测台）

- 来源：报告库 / 股票清单 / CSV（CSV 支持异步任务与取消）；权重：等权 / 评分加权 / 自定义仓位（按初始资金百分比，不足 100% 留现金，0 只列出不持有）。
- 持有模式：交易日 / 工作日 / 自然日 / 指定日期卖出，持有期上限 **750**（约 2 年交易日或 730 自然日）；固定持有期策略可选**卖出价口径**：到期收盘（默认）/ 区间均价（每日收盘价等权平均）/ 区间最高（日线最高价，参考；不覆盖标准成绩单行）。
- 净值曲线逐日计算，画图按跨度自动抽稀（保留买卖日与净值低点），可手动选逐日 / 每周 / 每月，可切换资金 / 收益率%；指标含组合收益、年化、基准收益、超额收益、最大回撤、胜率、现金占比、最佳/最差个股等。
- 策略：固定持有期（默认）、**网格 + 倍投 + 目标止盈**、**优等生（N 只等权 · 红利再投 · 长期持有）**，以及策略模板（`GET /api/backtests/presets`）。
- 行情：个股前复权日线多源回退（新浪 → 腾讯 → 东财），进程内缓存 10 分钟 + 按日磁盘缓存 `data/cache/history/`（跨上海自然日或 15:30 失效；`MARKET_DISK_CACHE=0` 关闭）。历史行情可直接在历史区间跑回测：批量分析把「分析截止」设为过去日期即可立即算完历史档位，复盘页也可自选买入 / 卖出日期。
- 分红口径只有一个：**实际分红**——`data/dividends/dividend_events.csv` + `app/services/dividends.py` 把前复权还原成不复权价，在除权除息日按实际每股现金/送转入账，红利税按持有期（≤30 天 20%、≤1 年 10%、>1 年 0%）。
- 命令行：`python scripts/grid_backtest.py ...`（`--strategy best_student` 等，复用同一套回测服务与行情缓存）。

### 设置

- **投资政策**：编辑并保存 `portfolio_policy`（与研究标准里的 `POLICY.md` 分开管理）。
- **标准与版本**：只读展示 `standards/VERSIONS.json` 与 POLICY / METHOD / PROTOCOL 原文；当前 POLICY 为 `v0.1.0-draft`（**未签字**，AI 不得替用户修改），METHOD v0.3.0 / PROTOCOL v0.2.0 生效；可打开阅读器查看。
- **规则**：统一规则目录，按用途分组——「回测用规则（批量分析 / 规则成绩单）」「当下用规则（外部 agent / 研究流程）」「流程预设（当下用）」；个股规则可编辑（编辑器里可选回测用 / 当下用 / 通用），选股 / 持仓规则只读；打开规则编辑器 / 提示词管理弹窗。
- **上下文**：「生成今日上下文」，管理 `data/analysis/context_*` 列表，查看 / 导出 `.md`。
- **数据与缓存**：导入入口、导出说明与本地数据路径一览。

## 研究标准（`standards/`，round_02 起）

任何分析/研究任务开始前先读 `standards/`：

- `standards/VERSIONS.json`：当前生效版本（policy 0.1.0-draft 待签字 / method 0.3.0 / protocol 0.2.0 / schemas 0.2.0）。
- `standards/POLICY.md`（政策，只有用户能签字修改）、`METHOD.md`（证据 S1–S4、论据 M1/M2/M3、决策卡 0–7 段、行业指标、数据口径）、`PROTOCOL.md`（与 agent 交互原则）、`README.md`（版本管理与变更流程）。
- `schemas/` 四个 schema、`examples/` 决策卡样例、`fixtures/` 回归事实快照、`rounds/2026-12-30/manifest.json` 轮次清单、`changelog/`。
- 交付前校验：`python standards/scripts/validate.py all`；回归：`pytest tests/test_round02_regression.py -q --tb=short -p no:cacheprovider`（5 个 xfail = 已知待修口径 bug，见 METHOD §10 backlog；依赖的同级目录 `../a-share-value-screen` 不存在时该文件自动跳过）。
- `standards/proposals/` 目前只保留最新的 `PROPOSAL_PROMPT_STANDARD_v2.3.0.md`（提议，未生效）；早期起草版本已按清理决定移除。

## 目录结构

```text
app/
  main.py                 FastAPI 路由（页面 + /api/*）
  config.py               环境变量
  database.py             SQLite 初始化
  models.py               持久化模型
  schemas.py              请求体
  utils.py                解析、指标、占位符
  cli.py                  本地 CLI（python -m app.cli）
  services/
    valuation.py          唯一估值出口 ValuationService.snapshot
    holdings.py           持仓账本（费用估算、买卖流水、账户）
    alerts.py             投资政策 / 逻辑档案 / 提醒引擎（三条规则）
    holdings_analysis.py  上下文导出、报告读写、复核状态
    proposals.py          报告提交门、提案与版本
    analysis_meta.py      标准 / 决策卡 / 上下文 / 统一规则目录（只读）
    analysis_tasks.py     行业先判分析任务（计划 / 锁定 / 对比）
    analysis_service.py   批量分析与重跑（调用当前批量分析引擎）
    agent_provider.py     批量分析引擎通道：OpenCode CLI（默认）+ 工厂（可扩展 Codex / Claude 等）
    ai_provider.py        DeepSeek 兼容调用（ANALYSIS_PROVIDER=deepseek 时使用；可选）
    backtest_service.py   回测引擎（固定 / 网格 / 优等生）
    grid_strategy.py      网格 + 倍投 + 目标止盈
    best_student.py       优等生策略
    portfolio_curve.py    净值曲线 / 抽稀 / 年化等纯函数
    dividends.py          实际分红口径与红利税
    market_service.py     日线 / 指数多源回退 + 缓存
    quotes.py             腾讯实时行情 + 汇率
    kline.py / codes.py   K 线数据 / 代码与币种规范化
    watchlist_review.py   选股评分快照只读展示
    prompt_service.py / prompt_stats.py / prompt_templates.py / stock_service.py / report_export.py / csv_backtest.py / backtest_presets.py / batch_analysis_prescreen.py / stock_think_info_fetcher.py
  templates/index.html    V2 外壳 + 旧 7-tab 页面 DOM + 弹窗 / K 线抽屉
  static/
    app.js                旧 7-tab 与共用引擎（弹窗 / 回测 / K 线 / 数据加载）
    redesign.js / redesign.css   V2 外壳层（分析 / 持仓 / 复盘 / 设置）
    styles.css            基础与旧页面样式
    vendor/chart.js-4.4.0 本地 Chart.js
standards/                 研究标准、schemas、examples、fixtures、rounds、changelog、proposals、scripts/validate.py
tests/                     离线 pytest（APP_DATA_DIR 隔离）
scripts/                   数据抓取与命令行脚本（fetch_* / grid_backtest.py / seed_preset_lists.py / test_market_akshare_integration.py）
data/                      运行数据（app.db、contexts/reports、watchlist、tasks、preset_lists、dividends、trade_calendar、stock_industry、cache）
docs/                      本地开发与数据库说明；agent_playbooks 旧手册（仍被引用）
.claude/skills/holdings-review/   持仓复核 skill 与 references/roles
AGENTS.md                  给 Codex / 其他 coding agent 的说明
```

## 快速开始

1. 创建虚拟环境并安装依赖

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

2. 复制环境变量模板（按需修改）

```powershell
Copy-Item .env.example .env
```

- Web 地址/端口：`APP_HOST` / `APP_PORT`（默认 `127.0.0.1:8000`）；数据库：`DATABASE_URL`（默认 `sqlite:///./data/app.db`）；数据根目录可用 `APP_DATA_DIR` 覆盖。
- **日常使用不需要任何 API key**；批量分析默认用本机 OpenCode CLI（`ANALYSIS_PROVIDER=opencode`，自动查找 PATH / 桌面版自带 CLI，也可用 `OPENCODE_BIN` 指定；可选 `OPENCODE_MODEL` / `OPENCODE_AGENT`）。只有切到 `ANALYSIS_PROVIDER=deepseek` 才需要 `.env` 的 `DEEPSEEK_API_KEY`。

3. 启动

```powershell
.\.venv\Scripts\python.exe -m app --reload
```

也可以直接 `uvicorn app.main:app --reload --port 8000`（此时以命令行参数为准）。浏览器访问 `http://127.0.0.1:8000`，接口文档在 `/docs`。数据库、落盘目录与端口约定见 [docs/本地开发与数据库说明.md](docs/本地开发与数据库说明.md)。

## 数据与缓存

| 路径 | 说明 |
| --- | --- |
| `data/app.db` | 生产库：股票 / 清单 / 提示词（规则）/ 报告 / 回测 / 持仓 / 流水 / 账户 / 政策 / 逻辑档案 / 提醒事件 / 提案 / 策略版本 |
| `data/analysis/` | `context_YYYY-MM-DD.md/.json` 与 `report_*.md`（持仓分析） |
| `data/watchlist/` | `review_*.json` 与报告 Markdown（选股评分快照，只读展示） |
| `data/tasks/` | `task_*.json`（行业先判分析任务） |
| `data/preset_lists/` | 预设清单快照（指数成分 / 基金重仓），`scripts/fetch_preset_lists.py` 拉取，`scripts/seed_preset_lists.py` 幂等写入清单 |
| `data/dividends/` | `dividend_events.csv` / `fhps_by_period.csv`（`scripts/fetch_dividends.py`） |
| `data/trade_calendar.csv` / `data/stock_industry.csv` | 交易日历（`scripts/fetch_calendar.py`）/ 申万行业映射 |
| `data/cache/history/` | 行情磁盘缓存（可随时删除重建） |

## 测试与校验

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest tests/ -q -p no:cacheprovider
.\.venv\Scripts\python.exe standards/scripts/validate.py all
```

- 测试不出网、不调 DeepSeek，每个用例写自己的临时 `APP_DATA_DIR`，不会碰 `data/`。
- `tests/test_frontend_logic.py` 需要本机有 `node`（没有则自动跳过），用来核对前端与后端的解析/信号口径。
- 依赖同级目录 `../a-share-value-screen` 的用例（`tests/test_round02_regression.py` 及 `tests/test_watchlist_review.py` 的 2 个 real_strict 用例）在该目录不存在时自动跳过，目录存在时照常执行。
- 当前基线（缺少 `../a-share-value-screen` 时）：**519 passed, 8 skipped, 1 xfailed**（8 个 skip = 6 个 round_02 外部依赖用例 + 2 个严格版留档契约用例）。
- 外网冒烟（会打 AkShare）：`python scripts/test_market_akshare_integration.py --quick`（回测行情 + 基准）或 `--fetcher`（全部接口 + InfoFetcher 全链路）。

## 关键约束

- **只读真源**：agent 不修改 `data/app.db`，不直接改持仓 / 投资政策 / 逻辑档案 / 提醒；想改只能写进报告 `proposals`，由用户在界面采纳或拒绝。
- **无未来信息**：送 AI 的日线、估值取到 `analysis_cutoff` 为止；历史回放时财务指标只保留法定披露期限已过的报告期，十大股东取披露期限已过的最近一期（剔除项写进「警告」段）。
- **回测价格**：个股用前复权日线，买入取截止日之后第一个交易日开盘价；主口径为第 N 个交易日收盘价卖出，另记录区间均价与区间最高（日线最高价，仅参考）；新浪 / 腾讯取不到才退东财不复权收盘兜底。
- **批量停止 / 删除保护**：排队 / 分析中的报告不能删；对应股票也不能删，避免批次计数凑不齐。
- **提示词（规则）版本**：一旦出过报告，版本号、模板与模型参数锁定（只能改名称、状态、启用），要改请复制为新版本。
- **提示词占位符**：`{symbol}` `{stock_code}` `{stock_name}` `{data_text}`（= `{latest_data}`）`{cutoff_date}`；其它 `{名字}` 保存时拒绝；分析截止时间不能晚于今天（上海自然日）。

## 遗留功能（保留，未在 V2 主导航暴露）

按 `AGENTS.md` 约定，旧的 lists / analysis / backtest 相关功能**不要改动**；它们仍保留在代码与 `index.html` 旧页面 DOM 中（V2 只隐藏、复用）：

- 旧「股票列表管理台 / 股票批量分析台 / 提醒中心 / 持仓分析 / 选股评分」7-tab 页面 DOM、`app.js` 中对应渲染代码、`styles.css`；旧接口（如 `/api/files/batch-results*`、`/api/stock-lists/filter-from-reports`、`/api/prompts/{id}/archive`）与对应测试。
- **批量分析引擎切换**：默认 `ANALYSIS_PROVIDER=opencode`（`app/services/agent_provider.py` 调本机 OpenCode CLI）；`ANALYSIS_PROVIDER=deepseek` 时走 `app/services/ai_provider.py` 的 DeepSeek/OpenAI 兼容直连（需要 `DEEPSEEK_API_KEY`）；测试默认 `SKIP_AI_API=1` 走本地桩。V2「分析」页复用同一套批量运行 / 报告 / 成绩单接口，切换引擎不改数据结构。
- `docs/agent_playbooks/holdings_review.md`：旧手册，被 `PLAYBOOK_REL`、提示词与测试引用，保留原位。
- `standards/` 与 `AGENTS.md` 中引用的 `../a-share-value-screen`（试点样例、历史脚本）属于外部兄弟项目，本仓库不包含。
