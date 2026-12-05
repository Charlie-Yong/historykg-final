# HistoryKG 期末项目（v13 图谱赋能 Agent）

HistoryKG 是复旦《知识图谱概念与技术》2026 秋第九组的「GitHub 项目考古学家」系统。它将开源仓库中分散在 Issue、PR、评审评论、Git 提交、代码快照与正式发布里的演化事实构建为 **9 类实体、14 类有向关系、五级证据分层** 的显式知识图谱（Neo4j 5.26 + SQLite FTS5）。

## 本仓库主线（v13 脱敏版）

**`main` 分支已升级至 v13（图谱赋能 LLM 自主查证 / KG-empowered Agent）**，保留前期 HistoryKG v2 全部历史冻结基线实验（主仓库 `pallets/itsdangerous`，跨仓零代码迁移验证 `pallets-eco/blinker`）。

- **架构升级**：将本地 Neo4j 图谱、SQLite 标题/全文索引、完整冻结讨论与便携冻结 Git 核验回执（`git-evidence.jsonl`，含正式版/预发布/历史标签核验及第一父提交逐行补丁）封装为 5 个只读本地工具，允许开启适度思考的 LLM 多步按需查证与自我纠偏，工作台透明呈现「查证轨迹（图谱导航过程）」、五级证据卡片与 Neo4j 关系路径图，同时保留「快速单轮回答」与严格零模型调用的「只查证据（可离线）」。
- **核心实测结果（阶段三通用修正后）**：
  - 同资料 5 题（A）：**`13/13`**（中位 `5.35s`，追平本地 Codex `13/13 @ 61.80s`）；
  - 两套无编号教授盲测（B / C）：均达 **`14.5/15`**（在线 `10.5/11`、离线 `4/4` 严格 0 模型调用）；
  - 严苛 12 题（D）：由单轮图谱 `8.5/32` 跃升至 **`30.5/32`**（中位 `14.20s`）；
  - Blinker 跨仓零代码迁移（E，8 题）：**`17.5/18`**（GraphQL 官方 `Closes` 链直接绑定过关）；
  - 代码锁定后新增 4 道未见无编号盲测（F）：**`11.5/12`**；
  - 21 题同模型有/无图谱配对消融（A+D+F）：图谱 `55/57` vs 文本 `52/57`（胜 2 平 19 负 0，593/593 引文 100% 通过 Unicode 偏移核验；如实说明仅 `D/A12` 为内容净胜、`F/F2` 为文本臂第 7 步超时，小样本不做统计显著性宣称）。

| 要做的事 | 打开 |
| --- | --- |
| 核对新版 12 页期末 PPT | [12 页期末 PPT](demo/final/ItsDangerous-期末汇报.pptx)（预览见 `demo/final/previews/`） |
| 读 29 页技术报告 | [技术报告 PDF](output/pdf/ItsDangerous-技术报告.pdf) · [报告源码](reports/itsdangerous_final.md) |
| 启动工作台与练讲稿 | [v13 安装与五分钟讲稿](demo/final/ItsDangerous-操作与讲稿.md) · [答辩追问应答小抄](demo/final/答辩追问应答小抄.md) |
| 核对新版与历史实验 | [v13 图谱 Agent 评测汇总](evaluation/kg-agent-20261205/README.md) · [v2 历史实验汇总](evaluation/itsdangerous-v2-20261126/README.md) · [评测总索引](evaluation/README.md) |
| 查版本与课程核对清单 | [材料说明](demo/final/材料说明.md) · [课程要求与期末改进清单](deliveries/review/2026-11-20-课程要求与期末改进清单.md) |

## 开发与测试（Python 3.11）

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
```

Windows PowerShell 对应使用 `py -3.11 -m venv .venv`，再运行 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` 和 `.\.venv\Scripts\python.exe -m pytest -q`。从脱敏彩排包冷启动工作台见 [安装与五分钟讲稿](demo/final/ItsDangerous-操作与讲稿.md)。从公开仓库 URL 建图需要自行配置采集、Neo4j 5.26 和模型通道。[采集器说明](docs/collector.md) · [图谱检索说明](docs/graph_query.md) · [流水线接口](docs/public_interfaces.md)

## 目录结构

| 目录 | 用途 |
| --- | --- |
| `historykg/`、`app/` | 采集、知识抽取、Neo4j/SQLite 图谱检索、5 工具查证引擎（`agent_tools.py`/`agent.py`）与三档 Streamlit 工作台。 |
| `tools/`、`config/` | 便携启动（`serve_frozen.py`）、冻结 Git 回执生成（`freeze_git_evidence.py`）、打包器与隐私扫描。 |
| `demo/final/`、`reports/`、`output/pdf/` | v13 脱敏版 12 页 PPT、29 页论文式技术报告、图表、讲稿与追问小抄。 |
| `evaluation/` | `kg-agent-20261205`（v13 阶段二/三实测与 21 题消融）、`itsdangerous-v2-20261126` 与 `itsdangerous-final-20261121` 独立基线。 |
| `tests/`、`fixtures/`、`repro/` | 自动化回归测试（隔离 Neo4j/PostgreSQL 287 通过、0 跳过）、合成数据与旧版重建资源。 |

本仓库保留完整脱敏代码与材料；成员真实姓名、学号与组内互评仅保存在本地课程实名提交版，绝不纳入本仓库。早期协作规划、六人分工记录、期中材料与 Flask 基线可按原公开仓追溯：[原始提交和成员贡献历史](https://github.com/Charlie-Yong/relore-kg-archaeologist/tree/486448b77e7905c670e049418923d9e51c2cecb2)。
