# 盲预测 brief 模板（第一段：只给原始事实）

> 版本：`policy@{{policy_version}}` `method@{{method_version}}` `protocol@{{protocol_version}}` · 数据快照 `{{data_sha256_16}}` · 生成 `{{as_of}}`
> **本段禁止包含：卖方评级/一致预期/目标价、上一轮任何分数/判定/排名、行业资金流与新闻。** 只放 S1/S2 事实与行业模板。

## 0. 纪律
- 你只基于本 brief 的事实独立完成预测；不知道的写 `UNKNOWN`，禁止编造；禁止联网寻找他人结论（如可联网，只允许补原始披露）。
- 每只标的必须交：① 独立预测（见 §2）② 核心引擎卡 ③ 现金流/资本卡 ④ 一票否决项 ⑤ 数据缺口 ⑥ 3–5 条可证伪预测。
- 输出格式：`standards/templates/decision_card.md` 的 1–4、6、7 段；JSON 摘要按 `schemas/decision_card.schema.json`（对照前先不填对照项）。

## 1. 事实（每行带 fact_id / 来源等级 / 日期）
| fact_id | 项目 | 数值 | 来源(S1/S2) | 日期 |
| --- | --- | --- | --- | --- |
| {{fact_id}} | {{item}} | {{value}} | {{source}} | {{date}} |

- 5–10 年关键序列（营收/归母/扣非/OCF/capex/ROE/股本/每股分红/分红率）：{{table}}
- 行业模板参数（见 METHOD §4）：{{sector_template}}

## 2. 必答（独立预测）
1. 未来 3 年（2026–2028）关键数（非金融：归母/EPS/FCF；银行：EPS/ROE/NIM/信用成本/CET1；保险：OPAT/EV/NBV/DPS）——三情景（悲观/基准/乐观）+ 你的概率，写明每一档的驱动假设。
2. 核心引擎：1–2 个变量 + 敏感性表（±10%/±20% 或 ±50bp → EPS/FCF/EV/DPS）。
3. 现金流/资本：FCF = OCF − 维持性 capex（或金融替代指标）；分红覆盖。
4. 一票否决：列出至少 2 条"什么情况下直接不买"。
5. 数据缺口：写明确缺什么、影响哪个结论。

## 3. 输出
- 写入：{{out_path}}
- 必须包含 `versions`（policy/method/protocol/data_as_of）；不带版本号的输出无效。
