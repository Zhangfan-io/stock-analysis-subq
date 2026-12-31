# SubQ 如何利用本项目（不调用 DeepSeek）

副本位置：`C:\Users\12628\Desktop\Opencode\Stock_analysis_subq`
源目录：`C:\Users\12628\Desktop\Claude_Pj\Stock_analysis`（只读，未改动）

## 一、明确不用的部分

- `app/services/ai_provider.py`：DeepSeek（OpenAI SDK 兼容）调用入口。本次全程不配置 `DEEPSEEK_API_KEY`，不发送任何请求。
- 批量分析台里「送 AI」的链路（`analysis_service.py` 调用 `AIProvider` 的部分）。若需要启动 Web 应用排障，必须设置 `SKIP_AI_API=1`（会返回本地桩文本，不产生费用）。
- `.env` 中的 DeepSeek 配置。

替代方案：由 OpenCode 的 subagent（general/explore）承担「AI 分析」角色，每个 agent 读同一份数据正文、按同一套六维框架打分，实现多 agent 并行。

## 二、可直接复用的部分（真正的价值）

| 模块 | 可复用到什么 |
| --- | --- |
| `services/stock_think_info_fetcher.py` | **单只股票的数据正文构造器**：东财估值日表（PE/PB/股息率/市值）、财务分析指标（4 年历史、转置压缩）、十大股东、日线派生快照。且自带 point-in-time 纪律（按截止日截断、按法定披露期限过滤财报）。这正是深度分析阶段每个 agent 需要的输入。 |
| `services/market_service.py` | 日线多源回退（新浪前复权 → 腾讯 → 东财兜底）+ 进程内缓存 + 全进程串行限速（0.8~1.2s/请求）。回测和净值曲线共用。 |
| `services/batch_analysis_prescreen.py` | 初筛规则：ST/星号名称、银行、水泥/机场/高速/酒、PE>40 且 PB>10 双高估值。可作为漏斗第一层的剔除规则（规则可改，与行情层解耦）。 |
| `services/prompt_templates.py` | `DEFAULT_PROMPT_TEMPLATE`：六维框架（资本回报与利润真假 / 成长可续性 / 财务韧性 / 估值水位 / 催化剂 / 安全边际）+ 强制 JSON 输出契约（signal、confidence、composite_score、reason）。直接给 subagent 当评分清单用。 |
| `services/backtest_service.py`、`portfolio_curve.py` | 选中组合的收益验证：30/40/50 交易日收益、对照沪深300、最大回撤、逐日净值。 |
| `services/report_export.py`、`csv_backtest.py` | CSV 清单导入导出与异步回测任务的管线。 |
| `tests/` | 全部离线（不出网、不调模型），改代码后跑 `pytest tests/ -q` 保证契约不破。 |

## 三、接到本次 A 股 Top500 任务的方案

1. **全市场量化初筛（约 5000 只 → 约 800 只）**：用批量接口一次拉全市场（业绩报表一次 5800+ 行、分红送配一次 3600+ 行），按 ROE、毛利率、现金流、股息率、PE/PB 打分排序；名称类剔除规则复用 prescreen。
2. **深度分析（约 800 只 → Top500）**：对入围股票用 `StockThinkInfoFetcher` 生成数据正文（每只约 2~3 次网络请求，限速下约 3~4 秒/只），按行业分组，交给多个 subagent 并行，每个 agent 用六维框架评分并标记风险（财务造假疑点、商誉、质押、管理层）。
3. **合并去劣**：跨 agent 汇总，剔除「不值得投资」的（持续亏损、现金流造假疑点、资不抵债、行业衰退），其余按质量分 + 估值分两套排序，取并集 Top500。
4. **可选验证**：把 Top500 清单导入回测台，看 30/60 交易日相对沪深300 的超额收益，校准打分权重。

## 四、注意事项

- 全市场逐只拉数在限速 1s/请求下需要数小时，所以必须「批量接口初筛 → 短名单才逐只深度取数」。
- `stock_value_em` 等接口依赖东财域名，部分网络会断连（本机已出现 `spot_em` 失败），需要重试与多源回退。
- 本项目 pin 了 `pandas==2.2.3` 等版本，副本里用独立 `.venv`，不污染全局环境。
