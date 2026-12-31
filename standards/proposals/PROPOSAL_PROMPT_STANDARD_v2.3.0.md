# 提案：研究标准 v2.3（候选最终版 · 先分型再引擎 · 默认单票 · 银行试点）

> 状态：**提议（未生效）**。不修改现行 `POLICY.md` / `METHOD.md` / `PROTOCOL.md`；用户签字后才升版本 + changelog + 回归全绿。
> 提出：strategy_lab，2026-12-31。**取代** v2.2.0（及更早 v2.1/v2.0/v1.1/v1.0/v0.4）提案（仅作历史）。
> 依据：`strategy_lab/prompt_rules/STANDARD_v2.3.md`（standard@2.3.0-draft）｜`SYSTEM_PROMPT_v2.3.md`｜`rules_regression.py`（**37/37 PASS**）｜`strategy_lab/classify.py`｜`bank_engine.py`｜`decision.py`｜`scoring.py` + `scoring_2026-12-30.json`｜`v23_runs/`（15 只 FCF + 8 只银行 + 非银/ETF/负 FCF/合成边界）｜`evidence_audit/`。

## 1. 为什么改（用户反馈：不能拿 FCF 一把尺子量所有股票）

v2.2 实际只有一台引擎 FCF-VALUE-1.0，却默认回答所有股票：银行/保险/券商只能说“不适用/WAIT_DATA”；55 只非金融负 FCF 被硬套 FCF 估值；默认措辞“1–3 只”听起来像批量任务。v2.3 改为 **先分型 → 再选引擎 → 共用统一外壳**，并把 **一轮对话默认 1 只股票** 写成标准用法。

| 改动 | v2.2 | v2.3 |
| --- | --- | --- |
| 分型路由 | 无；所有股票走 FCF 或“不适用” | `classify.py` 确定性分型：nonfin_operating / bank / nonbank_fin / nonfin_loss / nonfin_neg_fcf / fund_etf / unknown；每类有 engine_id/covered/子标签 |
| 默认对话 | “默认 1–3 只” | **默认 1 只（一轮一只）**；一次给 2–3 只则各自独立成卡；无分组、无行业判断 |
| 银行 | 金融股 → WAIT_DATA | **BANK-PBROE-1.0（试点）**：BVPS、ROE_used=min(3y,TTM)、F0=BVPS×ROE_used÷12%、五档敏感性（基准/ROE−10%/COE13%/概率40-40-20/D2=0）、有效买线；未过回测/审计前**不得 BUY**；32 只全 B → 14 WAIT_EVIDENCE / 18 WAIT_BOTH / 0 BUY |
| 银行评分 | 不适用 | **S-SCORE 1.2-Bank**：银行池 32 只、factor=`bank_ey=eps_used/price`、N=32；与 FCF 分数不可比 |
| 非银金融（保险/券商/多元金融，18 只） | 金融不适用 | 明确未覆盖 → **WAIT_DATA**（不套 FCF；保险需 P/EV、NBV、偿付；券商需 PB-ROE、净资本） |
| 非金融负 FCF（55 只） | 硬套 FCF 估值/动作 | 不在 FCF-VALUE 域 → **WAIT_DATA**（有 V2/V3 硬否决则 AVOID）；亏损 → V2 **AVOID** |
| 基金/ETF、数据不足 | 未定义 | 未覆盖 → **WAIT_DATA**、不适用（类型） |
| 证据 A（银行） | 未定义 | 银行专项清单：**CET1/资本充足率、不良率、拨备覆盖率** + 年报 100% + 标准审计 + 附注清单 + 独立抽核；`bank_quality_verified=True` 才可 BUY |

**没改的**：15 只 FCF-VALUE 结果与 v2.2 **完全一致**（3 BUY / 9 WAIT / 3 AVOID；A=5/B=10）；证据 A 严格定义、五档敏感性/有效买线、V3 三年 FCF 覆盖、通用外壳（证据/硬否决/3 动作/卡/账本/不读持仓/不给仓位）；回测与审计数字未重跑（仍为探索性回测，不是实测）。

## 2. 实测结果（`v23_runs/`，数据日 2026-12-30）

- **最终 15 只（FCF-VALUE，结果不变）**：**3 BUY**（000651 格力、601919 中远海控、600741 华域）/ **9 WAIT** / **3 AVOID**（600461、601717、603596，V3）；证据 A=5/B=10；WAIT 归因 WAIT_BOTH 7 / WAIT_PRICE 1 / WAIT_DATA 1。
- **分型（475 只候选池）**：非金融经营型 370 / 银行 32 / 非银金融 18 / 非金融负 FCF 55；池内无亏损、无未知（用合成边界测试）。
- **银行 8 只样本**：0 BUY / 8 WAIT；000001 平安银行（价 12.30 ≤ 有效买线 13.76，WAIT_EVIDENCE，银行分 86/高）、601166 兴业银行（20.61 ≤ 21.14，WAIT_EVIDENCE，70/中）；600036 招商银行（45.26 > 38.06，WAIT_BOTH，需 −15.9%，42/中；B15 41.95、F0 52.70）；601398 工商银行（9.02 > 6.59，WAIT_BOTH，17/低）；宁波/农业/浦发/邮储均 WAIT_BOTH。全 32 只：14 WAIT_EVIDENCE / 18 WAIT_BOTH / **0 BUY**（证据 B + 试点引擎未过闸）。
- **未覆盖边界**：601318 中国平安、601601 中国太保、600030 中信证券、601211 国泰海通、000776 广发证券 → WAIT_DATA；510300/588000 ETF → WAIT_DATA；000027 深圳能源、001389 广合科技（FCF≤0）→ WAIT_DATA；合成亏损 → AVOID；合成缺行业 → WAIT_DATA。
- **回归**：`rules_regression.py` **37/37 PASS**（T33 分型、T34 银行引擎、T35 分型路由与 15 只不变、T36 v23 实测一致性、T37 文档/版本；更新 T12/T13/T28/T32 等）；`validate.py` 15 卡/账本/manifest 通过；`tests/test_round02_regression.py` 24 passed/1 xfailed；全量 512 passed/1 xfailed 不倒退。

## 3. 映射到现行 standards（签字后）

| 文件 | 建议变更 |
| --- | --- |
| `POLICY.md` | **不改**（P1/P2/P4/P7 仍待用户签）；10% 仓位上限仅临时口径 |
| `METHOD.md` | 增加“先分型路由表”（§3.0）、单票默认、银行 PB-ROE 试点公式、未覆盖类型 WAIT_DATA、银行专项证据清单、分引擎 S-SCORE |
| `PROTOCOL.md` | 决策卡机器字段增加 `security_type{type_id,engine_id,covered,subtype}`、`bank_metrics`；银行专项证据字段 `bank_quality_verified`；银行/未覆盖类型的 wait_reason/next_trigger 规则；预测账本按引擎写有效买线 |
| `changelog/*` | 若签字：记 v2.3（先分型再引擎、默认单票、银行试点）；新引擎过闸前只能标试点、不得 BUY |

## 4. 签字清单与未做项

- [ ] 用户签字 v2.3（`STANDARD_v2.3.md` / `SYSTEM_PROMPT_v2.3.md`）
- [ ] 用户签 POLICY（P1 单票上限、P4 门槛、P7 A/H 合并）
- 未做（不得声称已做）：**银行引擎点时回测/统计审计**（因此仅试点、不得 BUY）；银行专项证据审计（CET1/不良率/拨备覆盖率抽取）；保险/券商引擎（P/EV、NBV、偿付；券商 PB-ROE、净资本）；基金/ETF 规则包与数据；成长/扩张引擎；全 A 含退市历史池；第三方独立数据审计；独立上下文 LLM 红队 + 30–50 vignette 行为评测；2027 前瞻对账（0/45）；红利税/停牌/涨跌停模拟。
- **回测=探索性证据，不是实测**；本文件不构成投资建议。

*提案（未生效），待用户签字。*
