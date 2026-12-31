# 研究标准（standards）· round_02 协议（METHOD v0.3.0 / PROTOCOL v0.2.0）

> 这里管理的不是某一份报告，而是 **"AI 如何参与投资研究"的章程**：你的政策（POLICY）、研究方法（METHOD）、与 agent 交互的协议（PROTOCOL）、机器可校验的契约（schemas）和回归测试（tests）。
>
> 报告会过期，这套标准会复利。**报告里没有版本号的结论，不进预测账本、不可用于决策。**

## 0. 目录

```
standards/
  README.md                 ← 本文件：治理规则 + 版本管理 + 使用方式
  POLICY.md                 ← 你的投资政策（v0.1.0-draft，等你在选项里签字）
  METHOD.md                 ← 研究/证据/否决/决策卡/口径/流程（v0.3.0，生效；禁用股评/雪球/评论等来源）
  PROTOCOL.md               ← 与 agent 交互的原则 + 角色 + 系统提示词核心段（v0.2.0，生效）
  VERSIONS.json             ← 当前生效版本 + 文件（机器可读）
  changelog/                ← 每个版本一行：日期 / 谁 / 改什么 / 为什么 / 影响 / 回归
  schemas/                  ← decision_card / prediction_ledger / report_frontmatter / round_manifest
  templates/                ← brief_blind.md / brief_contrast.md / decision_card.md
  fixtures/                 ← 回归测试用的小型事实快照（来自 round_02_pilot 快照）
  rounds/2026-12-30/        ← 本轮 manifest（版本 + 数据哈希 + 锁定哈希）
  scripts/validate.py       ← 零依赖校验器：预测账本 / manifest / 决策卡 JSON
```

配套：
- 试点结果：`a-share-value-screen/output/round_02_pilot_2026-12-30/`（组合风险、三张决策卡、预测账本、方法草案 v0.1、14 条回归用例）。
- 回归测试：`tests/test_round02_regression.py`（pytest；含 R01–R14、契约校验、已知 bug 的 xfail）。

## 1. 四层对象（不要混在一起）

| 层 | 文件 | 谁能改 | 什么时候改 | 版本字段 |
| --- | --- | --- | --- | --- |
| **POLICY 政策** | `POLICY.md` | **只有用户**（签字+日期） | 极少；改了影响所有仓位与门槛 | `policy_version` |
| **METHOD 方法** | `METHOD.md` | 用户批准；AI 只能提 `proposals` | 每轮复盘后小步改；需 changelog + 回归 | `method_version` |
| **PROTOCOL 交互协议** | `PROTOCOL.md` | 同上 | 同上 | `protocol_version` |
| **契约** | `schemas/` + `scripts/validate.py` + `tests/` | 工程改动，随 METHOD 版本走 | 同 METHOD | `schema_version` |

**提示词（PROTOCOL）管态度与顺序；算术、口径、事实核对必须由代码/校验器/测试管。** 不要把全部规则塞进一个巨大的 system prompt —— 提示词越长越会被忽略；`PROTOCOL.md` 保持 1–2 页，细则在 `METHOD.md`，强制执行在 `schemas/` 与 `tests/`。

## 2. 版本规则（语义化 `MAJOR.MINOR.PATCH`）

- **MAJOR**：会改变结论/口径的规则（删卖方覆盖门槛、股息定义改变、门槛 12%→15%、一票否决清单变化）。不同 MAJOR 的结果**不可同榜比较**。
- **MINOR**：加字段/加规则但不推翻旧结论（新增一个行业指标、增加一条监控）。
- **PATCH**：措辞、错别字、表格排版。
- 每轮必须记录在 `rounds/<date>/manifest.json`：
  `policy_version / method_version / protocol_version / schema_version` + `data_snapshot_sha256` + `prompt_sha256` + `model` + `locked_at` + 遗留的 `known_limitations`。
- **轮前冻结、轮中不改**：一轮开始后版本号与 prompt 不得修改；发现漏洞只有两条路：写进 `known_limitations`，或中止开新轮。
- **轮次对比**：只和同 MAJOR 的上一轮比；跨 MAJOR 标"不可比"。

## 3. 变更流程（两步签字）

1. **提议（AI 可做）**：在 `standards/proposals/`（或对话里）写：改哪个文件、为什么（触发案例）、预期影响、需要哪些回归。
2. **批准（只有用户）**：
   - POLICY：你在 `POLICY.md` 的"签字"栏填 `姓名/日期`，或回复确认后由 AI 代填（必须记录原文）。
   - METHOD / PROTOCOL：你确认后升版本号 + 写 `changelog/` 一行 + 跑 `pytest tests/test_round02_regression.py -q` 全绿 + 归档旧版本内容（changelog 里保留摘要即可，git 历史即归档）。
3. **禁止**：AI 自行修改 POLICY；AI 在一轮中修改 METHOD/PROTOCOL；为了让测试通过而改期望值（除非用户批准并写明理由）。

## 4. 本轮状态（2026-12-30）

- `POLICY.md`：**v0.1.0-draft（未签字）**。有 3 个关键问题待你选：单票上限口径、70/30 路径、再平衡 vs 逻辑优先。签字前，所有买入价/仓位都是"研究口径下的条件值"。
- `METHOD.md` v0.3.0 / `PROTOCOL.md` v0.2.0：**生效（由用户 2026-12-30 同意）**。v0.3.0/v0.2.0 起：**禁止参考股评、雪球、股吧、论坛、评论区、大V/自媒体观点**（不采信、不引用，即使作反指）；S4 只保留公司特定事件线索。
- 试点轮 `rounds/2026-12-30/manifest.json`：记录本轮"标准制定前产生、事后补标版本"的 3 张决策卡与预测账本（诚实标注 retro-stamped）。
- 未改业务代码：`alerts.py` 两套口径、港股每手、`12/16/18` 脚本的股息/一致预期/新闻过滤等仍在 `METHOD.md §10` 的 backlog，改动需另开工程变更并跑本目录测试。

## 5. 给下一次使用的固定开场（可直接粘进 skill / agent 指令）

```
先读 Stock_analysis_subq/standards/PROTOCOL.md、METHOD.md、POLICY.md（版本见 VERSIONS.json）。
本轮必须遵守 PROTOCOL 的顺序（冻结数据 → 盲预测 → 对照 → 红队 → 决策卡 → 事实闸门 → 锁盘 → 发布 → 预测账本）。
输出前跑：python standards/scripts/validate.py check <产物>；并记录 policy_version/method_version/protocol_version。
没有版本号的结论不进预测账本、不可用于决策。
```
