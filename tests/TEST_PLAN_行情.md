# 行情功能测试计划（Test Plan）

> 版本：与当前代码库对齐（`MarketDataService`、`compute_technical_snapshot`、`StockThinkInfoFetcher`、分析准备链路、`report_export` 落盘）。  
> 目标：**验证从数据源到送模前全链路行为符合需求**，并在失败时**不调用 AI**、状态与落盘可审计。

---

## 1. 范围与术语

### 1.1 范围内（「行情」在本项目中的含义）

| 模块 | 职责 |
|------|------|
| `app/services/market_service.py` | AkShare 拉取日线/指数、基准代码别名、`_no_proxy` 网络区、`build_market_context` |
| `app/utils.py` → `compute_technical_snapshot` | 由日线 DataFrame 计算 MA、收益、波动、量比等 |
| `app/services/stock_think_info_fetcher.py` | 东财个股信息、日线标准化、`price_summary`、筹码/估值等段落（送 AI 的文本） |
| `app/services/analysis_service.py` | `_prepare_report_bundle`：拉日线 → `build_market_context` → InfoFetcher → `write_market_io_files`；失败走 `_abort_prepare_due_to_market_data` |
| `app/services/report_export.py` | `data/{日期}/info/`、`data/{日期}/reports/` 落盘与命名 |
| `app/services/backtest_service.py` | 依赖 `fetch_history` 的历史区间（与行情数据质量相关） |

### 1.2 范围外（本计划不展开）

- LLM 内容质量、提示词文学性（另有 AI 评测维度）。
- 前端 UI 交互细节（可单列 UI 测试计划，此处仅 API/JSON 契约）。

### 1.3 需求追溯（高层）

- **R1**：能稳定拉取 A 股日线（含重试与代理处理），空数据有明确失败路径。  
- **R2**：结构化 `market_snapshot` 与送模文本一致、可读、关键数值非空（在数据存在时）。  
- **R3**：行情失败时报告 `failed`，**不进入** InfoFetcher 成功路径后的 AI 调用。  
- **R4**：落盘路径为 `data/{UTC日期}/info` 与 `reports`，文件名含代码与简称。  
- **R5**：批量停止、并发下的行情阶段与状态机一致。

---

## 2. 测试分层与门禁

| 层级 | 说明 | 建议门禁 |
|------|------|----------|
| **L0 静态** | ruff/mypy（若启用）、import 检查 | PR 必过 |
| **L1 单元** | 纯函数/DataFrame，无网 | PR 必过 |
| **L2 服务集成** | mock AkShare/DB，验证 `AnalysisService` 分支 | PR 必过 |
| **L3 HTTP E2E** | TestClient + monkeypatch 行情 | 每日/合并前 |
| **L4 外网真实** | `SKIP_AKSHARE_LIVE!=1` 时跑东财 | 发布前/每周 |

---

## 3. 环境与数据矩阵

### 3.1 环境变量

| 变量 | 影响 | 测试要点 |
|------|------|----------|
| `SKIP_AKSHARE_LIVE=1` | 跳过真实 AkShare 用例 | CI 默认 |
| `AKSHARE_ACCESS_INTERVAL_MIN/MAX` | 请求间隔 | 并发压测时可调小以缩短；验证不误删锁 |
| `ANALYSIS_SNAPSHOT_TO_INFO_GAP_MIN/MAX` | 分析线程休眠 | 边界 `hi<lo` 应对调 |

### 3.2 股票代码矩阵（拉网时用）

| 类型 | 示例代码 | 验证点 |
|------|----------|--------|
| 深市主板 | `000001` | 日线、`format_symbol` → sz |
| 沪市主板 | `600000` | 日线、sh |
| 创业板 | `300750` | 日线、sz |
| 科创板 | `688981` | 日线、sh |
| 代码缺位 | `2594` | `_normalize_a_share_code` → `002594` |
| 带前缀 | `sz000001` | 规范化 |

### 3.3 DataFrame 形态矩阵（单元测试）

- 标准中文列：`日期/开盘/收盘/最高/最低/成交量`  
- 英文列：`date/open/close/high/low/volume`  
- `DatetimeIndex` + `close`/`volume`  
- 全日 `成交量==0`（不误删行）  
- 缺失 `收盘` 行、`NaT` 日期  
- 行数 < 20（`return_20d` 等为 `None` 的预期）

---

## 4. 详细用例清单（按模块）

以下用例 ID 建议在 `pytest` 的 `parametrize` 或注释中引用，便于缺陷关联。

### 4.A `MarketDataService`（`market_service.py`）

| ID | 场景 | 前置 | 步骤 | 期望结果 | 自动化现状 |
|----|------|------|------|----------|------------|
| MKT-A01 | `fetch_history` 成功 | 外网 | 拉 `000001` 近 120 日 | 非空；含 `日期/开盘/收盘`；按日期升序 | `test_backtest_service.py` 部分用例 |
| MKT-A02 | `fetch_history` 空区间 | 外网或 mock | start>end | 空表或空 DataFrame，列结构一致 | **待补**：mock 返回 empty |
| MKT-A03 | `fetch_history` 异常 | mock `ak.stock_zh_a_hist` 抛错 | 调用 | 经 tenacity 重试后仍失败则抛异常；分析层捕获并 failed | **待补**：单测只测 service |
| MKT-A04 | `build_market_context` 正常日线 | 构造 250 行 OHLCV | 调用 | `stock_code/name/cutoff` 正确；`technical` 非空；`recent_prices` 长度 ≤10；`data_source==akshare` | **待补** |
| MKT-A05 | `build_market_context` 空日线 | `daily` 空 | 调用 | `technical=={}`；`warning` 含无可用日线；`recent_prices==[]` | **待补** |
| MKT-A06 | `fetch_basic_info` 中英文列 | mock DataFrame `item/value` 与 `项目/值` | 调用 | 字典键非空 | **待补**；与 fetcher 字典逻辑可对齐 |
| MKT-A07 | `fetch_benchmark_history` 别名 | `HS300` / `000300` | 调用 | 能走指数或回退股票接口之一，返回有序 DataFrame | **待补** |
| MKT-A08 | `_normalize_benchmark_code` | 非法/空字符串 | 调用 | 不崩溃；空返回空 | **待补** |

### 4.B `compute_technical_snapshot`（`utils.py`）

| ID | 场景 | 步骤 | 期望 | 自动化现状 |
|----|------|------|------|------------|
| MKT-B01 | 满窗口数据 | 构造 >60 根 K | `ma5/ma20/ma60`、`return_20d/60d`、`volatility_20d`、`volume_ratio_20d` 类型与范围合理 | **待补** |
| MKT-B02 | 短序列 | ≤20 根 | `return_20d` 为 None；不抛错 | **待补** |
| MKT-B03 | 全 NaN 收盘 | dropna 后空 | 返回 `{}` | **待补** |
| MKT-B04 | 成交量 baseline 为 0 | 尾部均 0 | `volume_ratio_20d` 为 None | **待补** |

### 4.C `StockThinkInfoFetcher`（`stock_think_info_fetcher.py`）

| ID | 场景 | 期望 | 自动化现状 |
|----|------|------|------------|
| MKT-C01 | `_normalize_a_share_code` 各类输入 | 6 位、前缀、截断 | `test_stock_think_info_fetcher_unit.py` |
| MKT-C02 | `_standardize_daily_df` 英/中/索引 | 统一列名 | 同上 |
| MKT-C03 | 全零成交量 + cached_daily | `price_summary.last_price` 非空；`days_180` 合理 | 同上 |
| MKT-C04 | 个股信息为空 | `RuntimeError`，信息含代码 | **待补** mock |
| MKT-C05 | 日线无效 / `last_price` None | `RuntimeError` | **待补** mock |
| MKT-C06 | Live 东财 | 段落含 `# 个股信息`、`price_summary`、无 `last_price:null` | `test_stock_think_info_fetcher.py`（需非 SKIP） |

### 4.D `AnalysisService` 准备链路（`analysis_service.py`）

| ID | 场景 | 期望 | 自动化现状 |
|----|------|------|------------|
| MKT-D01 | `fetch_history` 抛错 | 报告 `failed`；错误信息含 AkShare；**无** AI 调用 | **待补** mock |
| MKT-D02 | 日线空 | 同上，`_abort_prepare_due_to_market_data` | **待补** |
| MKT-D03 | InfoFetcher 抛错 | failed；不 persist 成功快照 | mock 已有类似 batch 路径，可拆单测 |
| MKT-D04 | 成功路径 | `market_snapshot` 含 `technical`、`market_io_paths`、`info_fetcher_*` | `test_batch_analysis_persistence.py` |
| MKT-D05 | 批量 `stop_requested` 在日线后 | 取消 running，不送 AI | `test_analysis_batch_stop.py` |

### 4.E 落盘 `report_export`

| ID | 场景 | 期望 | 自动化现状 |
|----|------|------|------------|
| MKT-E01 | `write_market_io_files` | 路径 `data/{日}/info/`；文件名含代码、简称、rid、`_处理前行情`/`_处理后行情` | `test_stock_think_info_fetcher.py` |
| MKT-E02 | 空简称 | 文件名含 `未命名` | 同上 |
| MKT-E03 | `write_analysis_result_txt` | `data/{日}/reports/`；含 `_AI分析` | **待补** 断言 |

### 4.F HTTP / API（`main.py`）

| ID | 场景 | 期望 | 自动化现状 |
|----|------|------|------------|
| MKT-F01 | `GET /api/reports/{id}` | 完成态含 `market_snapshot` 结构字段 | E2E 中间接覆盖 |
| MKT-F02 | 批量创建→轮询完成 | 多份 `market_io_paths` 互不覆盖 | `test_batch_http_e2e.py`（视 mock） |

### 4.G 回测与行情耦合（`backtest_service.py`）

| ID | 场景 | 期望 | 自动化现状 |
|----|------|------|------------|
| MKT-G01 | `fetch_history` 有数据时回测落库 | 结构完整 | `test_backtest_service.py`（外网） |

---

## 5. 非功能与韧性

| ID | 类型 | 说明 |
|----|------|------|
| MKT-N01 | 重试 | `fetch_history` 使用 tenacity；记录第几次成功/失败日志 |
| MKT-N02 | 锁与代理 | 多线程同时 `_no_proxy` 不互相污染环境变量（压力脚本可选） |
| MKT-N03 | 限流 | 全批量 N 只股票时总耗时与失败率统计（手工或脚本） |

---

## 6. 测试执行顺序（推荐）

1. `pytest tests/test_stock_think_info_fetcher_unit.py tests/test_batch_analysis_persistence.py -q`（无网核心）  
2. `pytest tests/test_analysis_batch_stop.py tests/test_batch_http_e2e.py -q`  
3. `SKIP_AKSHARE_LIVE=0 pytest tests/test_stock_think_info_fetcher.py tests/test_backtest_service.py -q`（外网）  
4. `pytest` 全量  

---

## 7. 完成定义（Definition of Done）

- [ ] MKT-A04/A05/B01–B04 均有 L1 单测（不依赖外网）。  
- [ ] MKT-D01/D02 有 `AnalysisService` 级 mock 单测。  
- [ ] MKT-E03 有 `write_analysis_result_txt` 路径与命名断言。  
- [ ] CI 默认全绿；外网套件在 nightly 或手动开关下绿。  
- [ ] 本文件「自动化现状」列可改为「已实现」并链接到测试文件行号（维护责任：每次改行情逻辑同步更新本节）。

---

## 8. 附录：现有测试文件索引

| 文件 | 覆盖的行情相关点 |
|------|------------------|
| `tests/test_stock_think_info_fetcher_unit.py` | 规范化、标准化、全零量、mock collect |
| `tests/test_stock_think_info_fetcher.py` | 落盘目录、live AkShare |
| `tests/test_batch_analysis_persistence.py` | 批量成功、`market_snapshot`、落盘内容与 DB 一致 |
| `tests/test_analysis_batch_stop.py` | 批量停止与数据流说明 |
| `tests/test_batch_http_e2e.py` | HTTP 层与 mock 行情 |
| `tests/test_backtest_service.py` | 默认 `SyntheticMarketDataService`（无外网）；设 `RUN_LIVE_AKSHARE=1` 时走真实 AkShare |
| `tests/synthetic_market.py` | 合成日线与 `SyntheticMarketDataService` 实现 |

---

**文档维护**：行情相关 PR 必须更新第 4 节「自动化现状」或补充对应用例，避免计划与代码脱节。

**CI 默认**：`pytest tests/` 应 **26 项全部 PASSED、0 skipped**（不依赖东财/DeepSeek 外网）；真实数据源验证请本地设 `RUN_LIVE_AKSHARE=1` 后跑回测文件。
