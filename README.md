# AI 股票分析提示词回测与股票筛选系统

这是一个可直接运行的单体 Web 应用，用于管理多版本股票分析提示词、批量生成 AI 报告、自动回测交易信号，并对不同版本提示词的收益表现做可视化对比。

## 功能概览

- Web 图形界面，覆盖股票导入、提示词管理、单只分析、批量分析、报告历史、版本对比
- 提示词版本管理：创建、编辑、启用、归档，对比参数差异
- 股票列表管理：支持 CSV 文本粘贴、CSV/Excel 上传、从分析结果智能筛选生成新列表
- DeepSeek / OpenAI 兼容接口接入，支持通过 `DEEPSEEK_BASE_URL` 切换兼容服务
- AkShare 免费数据源接入，自动拉取 A 股历史行情和基础信息，生成 `latest_data`
- 鲁棒交易信号解析：兼容 JSON、标签和自然语言
- 自动回测引擎：默认生成 30/40/50 交易日回测，也支持手动自然日/交易日回测
- SQLite 持久化，程序重启后提示词、股票池、报告、批量任务和回测结果不丢失
- 未完成回测在重启后自动继续检查和补跑；未完成批量任务会自动恢复
- 分析依赖有效 `DEEPSEEK_API_KEY` 与可访问的兼容 API；未配置时启动后会在调用分析接口时报错

## 技术栈

- 后端：FastAPI + SQLAlchemy + SQLite
- 前端：服务端模板 + 原生 JavaScript + Chart.js
- 数据源：AkShare
- AI 接口：OpenAI Python SDK（兼容 DeepSeek base_url）

## 目录结构

```text
app/
  main.py                 FastAPI 入口
  config.py               环境变量配置
  database.py             数据库初始化
  models.py               持久化模型
  schemas.py              API 请求模型
  utils.py                解析与指标工具
  services/
    prompt_service.py     提示词版本管理
    stock_service.py      股票导入、列表管理、智能筛选
    market_service.py     AkShare 数据抓取
    ai_provider.py        DeepSeek 兼容 API 调用
    analysis_service.py   单只/批量分析与任务恢复
    backtest_service.py   回测计算与版本对比
  templates/index.html    Web 界面
  static/app.js           前端逻辑
  static/styles.css       UI 样式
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

- 设置 `DEEPSEEK_API_KEY`（必填，用于真实分析）
- 若使用 DeepSeek 官方，保留 `DEEPSEEK_BASE_URL=https://api.deepseek.com`

4. 启动应用

```powershell
uvicorn app.main:app --reload
```

5. 浏览器访问

```text
http://127.0.0.1:8000
```

## 关键约束说明

- 无未来信息：报告使用的行情数据截止到 `analysis_cutoff`；默认是当前时间。买入价始终取报告生成后第一个交易日开盘价。
- 自动回测：新报告会自动创建 30/40/50 交易日回测任务；若未来行情不足，则状态保持为 `pending`，下次启动或后台巡检时继续计算。
- 批量停止：停止按钮会设置 `stop_requested`，正在跑的单只不会被强制中断，但后续股票不会继续处理。
- 版本对比：当前对比页默认基于 30/40/50 交易日；手动回测可以选择 `calendar` 自然日。

## 建议验收流程

1. 在“股票列表管理”中粘贴以下内容导入：

```text
600519,贵州茅台
000858,五粮液
300750,宁德时代
600036,招商银行
601318,中国平安
000333,美的集团
002594,比亚迪
600276,恒瑞医药
601899,紫金矿业
002415,海康威视
```

2. 在“提示词管理”中编辑默认 `v1.0.0` 或创建 `v2.0.0`
3. 在“报告生成”中做单只分析，再选择多只股票发起批量分析
4. 在“股票列表管理”中按 `买入 + 置信度 >= 0.7` 生成新子列表
5. 在“版本对比”中勾选一个或多个提示词版本，查看 30/40/50 交易日对比图

## 自动化验收（pytest）

HTTP 级批量分析 E2E（假行情与假 AI，无需真实 `DEEPSEEK_API_KEY`）：

```powershell
pytest tests/test_batch_http_e2e.py -v
```

更多分层用例与 CI 约定见 `tests/TEST_PLAN_行情.md`；全量可执行 `pytest tests/ -q`。

## 后续可扩展方向

- 接入更丰富的数据：财务报表、新闻、行业指标、资金流
- 将后台任务替换为 Celery / RQ
- 增加多资产支持，如港股、ETF、加密货币
- 增加登录与多用户隔离