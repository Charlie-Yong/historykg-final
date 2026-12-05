# ItsDangerous v2 期末增强实证评测汇总（2026-11-26）

本目录收录 **HistoryKG v2** 围绕可扩展性、时序增量演化、决定抽取去噪与盲测、问答延迟-准确率 Pareto 前沿、Codex CLI 通用 Agent 双口径审计、8 道未见题盲测、第二仓库零改造迁移与 `v7` 便携冷启动复演的全部机器可读产物与可复现脚本。

> **口径与版本隔离铁律**：本目录验证主基线为 `pallets/itsdangerous`（冻结于 `2026-11-16T06:31:18Z`，`672971d66a2ef9f85151e53283113f33d642dabd`，`dataset:0c94c5af1f7f64c628c4a7fe05b496647ad8ef760e18eee01287fd43f1ea3ef2`）与第二仓库 `pallets-eco/blinker`（`dataset:ea5bc3a05942f191c9fb23f8eb268e15b50b5e70946202b8d2052c1b6170f4d4`）；`2026-10-30` Flask 正式实验与 `2026-11-21` ItsDangerous v1/v6 基线（[qa-summary.json](../itsdangerous-final-20261121/qa-summary.json)）均独立保留，跨版本实体数与指标严禁相加或混写。详细解读见 [期末技术报告](../../reports/itsdangerous_final.md)。

---

## 一、实验产物与脚本索引

| 类别 | 文件 | 核心内容 |
| --- | --- | --- |
| 扩展性基准脚本 / 结果 | [bench_scaling.py](bench_scaling.py) · [scaling-benchmark.json](scaling-benchmark.json) | Neo4j 5.26 下 `1x` / `5x` / `10x` 克隆压测（`snapshot` vs `cypher_subgraph` 延迟与 `1x` 路径等价性） |
| 时序增量脚本 / 结果 | [eval_incremental.py](eval_incremental.py) · [incremental-summary.json](incremental-summary.json) | `T1(<=2018-10-31) → T2(<=2021-05-31) → T3(全历史)` 增量 `apply_delta` 等价性与时间探针 |
| 抽取对比脚本 / 结果 / 逐条审计 | [eval_extraction_v2.py](eval_extraction_v2.py) · [extraction-v2-summary.json](extraction-v2-summary.json) · [extraction-v2-audit.json](extraction-v2-audit.json) | `PROMPT_V1` vs `PROMPT_V2` 在 `orig30` 与不相交 `heldout20` 上的双数据集评测（`glm-5.3` 异构裁判） |
| 问答对比脚本 / Pareto / 未见盲测 | [eval_qa_v2.py](eval_qa_v2.py) · [qa-pareto-summary.json](qa-pareto-summary.json) · [qa-unseen-summary.json](qa-unseen-summary.json) | 公共 6 题 Pareto 寻优、Codex CLI `E` 组双口径审计、`U1–U8` 密封盲测 |
| 跨仓迁移脚本 / 结果 | [eval_second_repo.py](eval_second_repo.py) · [blinker-generalization.json](blinker-generalization.json) | `pallets-eco/blinker` 零代码修改端到端建图、GraphQL `Closes` 捕获与 `BL1–BL6` 问答对照 |
| 预算护栏与冷启动复演收据 | [budget_guard.py](budget_guard.py) · [portable-rehearsal-v7.json](portable-rehearsal-v7.json) | 15.0 CNY 硬上限守卫与 `v7` 解包冷启动实测收据（Neo4j 导入、离线回放、6 题实时快问） |
| 12 月 4 日同资料补测 | [same-corpus-followup-20261204.json](same-corpus-followup-20261204.json) | 五道新题，纯文本 7/13、中位 7.33 秒，图谱 11/13、中位 7.91 秒，本地 Codex 13/13、中位 61.80 秒。A/B 共用模型，Codex 可查本地 Git。采集、抽取、建图另计。按本组五题口径解读。 |
| v12 工作台本机验收 | [portable-rehearsal-v12.json](portable-rehearsal-v12.json) | 真实在线新题、模拟故障后本机查证和外仓拒答。v12.1 早期无编号预检与 v12.2 成品包实测/浏览器验收见[本地教室盲测验收单](../../../../05-冲A复核/复核记录/教室盲测验收单.md)，不并入历史问答分数；实际教室待测。 |

---

12 月 5 日另有 v12.2 解包成品六题本机验收，在线首答 7.5/11，只查证据 4/4。该轮统计对应本机浏览器首答，配套报告与课件沿用上表的冻结结果。[实测记录](../../../../05-冲A复核/复核记录/v12.2-教授模拟评分与新盲测.md)

## 二、已核实关键指标摘要

1. **图谱规模扩展性（[scaling-benchmark.json](scaling-benchmark.json)）**
   - `1x`（4,067 实体 / 11,674 关系 / 7,417 来源 / 14,897 证据）：`snapshot` P50 `2107.36 ms`（P95 `2664.30 ms`）vs `cypher_subgraph` P50 `556.16 ms`（P95 `799.45 ms`），P50 提速 **3.79x**（P95 **3.33x**）；6 类代表性查询路径数量 `paths_equal=True` 达 6/6，Top 候选 `top_candidates_equal=True` 达 4/6（`change`/`timeline` 因平局排序略有差异）。
   - `5x`（20,335 实体 / 58,370 关系 / 37,085 来源）：`snapshot` P50 `11615.32 ms`（P95 `14573.39 ms`）vs `cypher_subgraph` P50 `2082.47 ms`（P95 `3426.92 ms`），P50 提速 **5.58x**（P95 **4.25x**）。
   - `10x`（40,670 实体 / 116,740 关系 / 74,170 来源 / 148,970 证据）：`snapshot` P50 `23515.64 ms`（P95 `31421.50 ms`）vs `cypher_subgraph` P50 `3015.58 ms`（P95 `6324.91 ms`），P50 提速 **7.80x**（P95 **4.97x**）。
2. **时序增量演化与等价性（[incremental-summary.json](incremental-summary.json)）**
   - `T1 (<=2018-10-31)`：2,528 来源 / 1,741 实体 / 3,375 关系（写入 `4532.38 ms`；`slice_package` 通过 Commit/Tag 日期映射、Issue/PR `created_at` 及仓库级 JSON 列表逐条目截断，彻底消除无 `occurred_at` 未来来源泄漏，三项探针 `has_pr152=false`、`has_220_release=false`、`has_pr372=false`）。
   - `T2 (<=2021-05-31)`：4,807 来源 / 2,861 实体 / 7,053 关系，增量 upsert `2,286` 来源 / `1,122` 实体 / `3,678` 关系（`delta_ms=1721.71 ms`；`q_simplejson_pr152` 从 `has_pr152: false` 切换为 `true`，`2.2.0` 与 `PR #372` 仍保持 `false`）。
   - `T3 (2026-11-16)`：7,417 来源 / 4,067 实体 / 11,674 关系，增量 upsert `2,614` 来源 / `1,209` 实体 / `4,621` 关系（`delta_ms=2604.35 ms` 对比全量 `full_rebuild_ms=3088.00 ms`，写入提速 **1.19x**）。三项探针均切换为 `true`，T3 的对象计数相等且 `fingerprint_equal=true`。
   - 压测用同一冻结图谱复制到 5x、10x。增量计时只覆盖 Neo4j 存储层，冻结切片和 SQLite 索引在计时前准备。两项均为受控工程验证。
3. **决定抽取 `PROMPT_V1 → PROMPT_V2`（[extraction-v2-summary.json](extraction-v2-summary.json)）**
   - **`orig30`（30 单元 / 18 金标 / 17 理由需核）**：`v1` 为 `10 TP / 15 FP / 8 FN`，Precision `0.4000` `[0.2340, 0.5926]`、Recall `0.5556` `[0.3372, 0.7544]`、F1 `0.4651`、理由覆盖 `5/17 = 0.2941` `[0.1328, 0.5313]`、`bot_bump=8`；`v2` 提升为 `10 TP / 5 FP / 8 FN`，Precision **`0.6667`** `[0.4171, 0.8482]`、Recall `0.5556` `[0.3372, 0.7544]`、F1 **`0.6061`**、理由覆盖 `9/17 = 0.5294` `[0.3096, 0.7383]`、`bot_bump=0`。
   - **`heldout20`（不相交 20 单元 / `14` 已解析参考 + `1` 条 `unresolved_references`）**：严格按 `reference_complete=False` 口径将汇总字段 `precision` / `recall` / `f1` / `rationale_coverage` 保留为 `null`；已解析条件计数下，`v1` 为 `9 TP / 8 FP / 5 FN`（条件 Precision `52.9%` `[0.3096, 0.7383]`，理由覆盖 `3/8`，`bot_bump=6`），`v2` 提升为 `9 TP / 3 FP / 5 FN`（条件 Precision **`75.0%`** `[0.4677, 0.9111]`，理由覆盖 `5/8`，`bot_bump=0`）。
   - **失败块与覆盖**。按 v1 → v2，`orig30` 模型块成功数为 28/29 → 27/29（失败块 1 → 2），成功讨论为 28/30 → 27/30，两版另各有同一个空文本单元未生成块。`heldout20` 模型块与成功讨论均为 18/20 → 20/20（失败块 2 → 0）。端到端计分保留失败块所在讨论中的漏抽，`orig30` v2 的 8 个 FN 有 7 个落在失败讨论，`heldout20` v1 的 5 个 FN 有 3 个落在失败讨论。
   - **共同成功覆盖条件**。在两版都处理成功的 26 个 `orig30` 讨论上，TP/FP/FN 为 **6/15/5 → 10/5/1**，精确率 **28.6% → 66.7%**、召回 **54.5% → 90.9%**。在共同成功的 18 个 `heldout20` 讨论上，按已解析参考，TP/FP/FN 为 **9/8/2 → 8/3/3**，精确率 **52.9% → 72.7%**、召回 **81.8% → 72.7%**。该组仍有 1 条未决参考，严格指标为空。此次对比使用原有逐条评分和参考，未重新调用模型。
4. **问答 Pareto 前沿、Codex CLI `E` 审计与未见 8 题盲测（[qa-pareto-summary.json](qa-pareto-summary.json)、[qa-unseen-summary.json](qa-unseen-summary.json)）**
   - **公共 6 题**。`B_v2_fast_nothink` 得 **17/17**，中位 **3.40 秒**。271 条引文逐字匹配冻结原文。论断是否有据由逐项评分判定。
   - **Codex CLI `E` 双口径公平审计**：全部 6 题端到端得 **`10.5/17`（61.76%）**，中位 **`230.07 s`**（Q1/Q5 因 `::browser-complete` 工具封装字符串覆盖正文得 0 分）；剔除框架封装故障后，有效自然语言 4 题（Q3/Q7/Q9/Q11）得 **`10.5/11`（95.45%）**，中位 **`262.6 s`**，单题消耗 **`1.496M–4.426M` input tokens** 与 `12,688–37,593` output tokens。
   - **8 道未见题 `U1–U8`**。`A_v2`、`B_v2_fast`、`B_v2_deep` 分别得 **14/22**、**20/22**、**19.5/22**。快问 U5、U8 复用先跑的 `A_v2` 答案，8 题混合中位 **2.98 秒**，未命中答案缓存的 6 题中位 **3.26 秒**。纯文本、深思档各 8 题未命中答案缓存，中位分别为 **2.71 秒**、**9.66 秒**。缓存状态来自原始查询回执的 `answer.cache_hit`。所有分数保留 8 题。
5. **第二仓库零代码改造迁移 `pallets-eco/blinker`（[blinker-generalization.json](blinker-generalization.json)）**
   - 未改动 `historykg/` 或 `app/` 业务代码直接端到端建图，`validation_status="ok"`，产出 **3,396 实体**（`Commit=317, Decision=151, Developer=44, File=578, Function=2097, Issue=54, Project=1, PullRequest=137, Release=17`）与 **5,958 关系**（真实捕获 GitHub GraphQL **`Closes=5`**，另有 `ClaimsToClose=5, MergedAs=87, ReachableIn=2368, Touches=281`）。
   - 6 道迁移验证题上，`B_v2_fast` 得 **12/13**，`A_v2` 得 **9/13**。图谱快问 BL1、BL4、BL6 命中答案缓存，6 题混合中位 **1.48 秒**，未命中缓存的 3 题中位 **3.33 秒**。纯文本 6 题均未命中答案缓存，中位 **3.06 秒**。
   - 部分题目和评分依据来自建成的图与冻结原文。BL2 特意选择具备完整证据链的样例，检验迁移后能否沿官方关闭、实际合并、文件改动查回已知事实。独立出题泛化仍需另行验证。
6. **`v7` 便携冷启动实机复演与实际经费（[portable-rehearsal-v7.json](portable-rehearsal-v7.json)）**
   - 从 `v7` 候选包解压后在干净隔离 Neo4j 上导入耗时 `7.143 s`（7,417 来源 / 4,067 实体 / 11,674 关系 / 14,897 证据），离线回放 6 题 100% 通过逐字校验，6 题实时快问中位 **`3.385 s`**（`Q1: 2.38s` – `Q5: 4.60s`，`reasoning_tokens=0`），花费 `0.055832 CNY`。
   - Phase 2 实验共享账本（435 次调用）实支 `7.261228 CNY`，加上 `v7` 冷启动复演 `0.055832 CNY`，总支出 **`7.317060 CNY`**（严格低于 `15.0 CNY` 上限）。

## 三、从本机保存的回执重算

以下命令从仓库根目录运行，使用原开发工作区 `.local/` 的冻结回执和原有评分，重算覆盖率、共同成功条件的指标与问答缓存计时。新仓克隆包含核对后的汇总，原始工作回执在本机保存。

```sh
PYTHONPATH=. .venv/bin/python evaluation/itsdangerous-v2-20261126/eval_extraction_v2.py --audit-saved
PYTHONPATH=. .venv/bin/python evaluation/itsdangerous-v2-20261126/eval_qa_v2.py --audit-saved-unseen
PYTHONPATH=. .venv/bin/python evaluation/itsdangerous-v2-20261126/eval_second_repo.py --audit-saved
```

2026-12-05 课程实名版同步到 v12.2，沿用本页对应的已冻结评测文件。课程工作区 `04-课程实名提交版/版本核验-v12.2.json` 记录与彩排包的逐文件对照及实名材料核验。
