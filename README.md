# HistoryKG 期末项目

HistoryKG 是复旦《知识图谱概念与技术》课程的 GitHub 项目考古学家。它用 Issue、PR、提交、发布记录和讨论构建知识图谱。提问时，系统沿关系找到相关原文，再把原文交给模型回答。普通文本检索也能回答找到即得的问题。图谱主要用于跨记录追查原因、实际改动和发布归属，结论仍需核对原文。

## 当前材料

**系统与实验使用 HistoryKG v2，课堂彩排使用脱敏候选 v11（课程实名提交版仅保存在本机隔离目录）。** 主验证仓库是 `pallets/itsdangerous`，Blinker 用于验证同一套程序能否换仓建图和检索证据。

| 要做的事 | 打开 |
| --- | --- |
| 上台放映 | [12 页期末 PPT](demo/final/ItsDangerous-期末汇报.pptx) |
| 读报告或更新正文 | [技术报告 PDF](output/pdf/ItsDangerous-技术报告.pdf) · [报告源码](reports/itsdangerous_final.md) |
| 启动工作台并练讲稿 | [安装与现场操作](demo/final/ItsDangerous-操作与讲稿.md) · [答辩小抄](demo/final/答辩追问应答小抄.md) |
| 核对实验结果 | [v2 汇总与脚本入口](evaluation/itsdangerous-v2-20261126/README.md) · [历史基线及证据索引](evaluation/README.md) |
| 查版本与验证状态 | [材料说明](demo/final/材料说明.md) · [课程要求与改进过程](deliveries/review/2026-11-20-课程要求与期末改进清单.md) |

## 运行

课堂使用本地 `HistoryKG-ItsDangerous-期末复核候选-v11.zip`（或本地隔离的课程实名提交包）。从解压包内的 `source/` 安装依赖，从解压根目录启动。[安装与现场操作](demo/final/ItsDangerous-操作与讲稿.md)

回放提供 6 道预设题。教室电脑还需实测 Neo4j 启动、实时模型连通和临时新题。

在此仓库中开发时，从仓库根目录安装。Python 版本使用 3.11。

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
```

Windows PowerShell 对应使用 `py -3.11 -m venv .venv`，再运行 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` 和 `.\.venv\Scripts\python.exe -m pytest -q`。从公开仓库 URL 建图需要自行配置采集、图数据库和模型通道。[采集器说明](docs/collector.md) · [流水线接口](docs/public_interfaces.md)

## 源码与验证资源

| 目录 | 用途 |
| --- | --- |
| `historykg/`、`app/` | 采集、知识抽取、图谱查询和 Streamlit 工作台。 |
| `tools/`、`config/` | 便携启动、候选包制作、脱敏扫描和本机配置示例。 |
| `demo/final/`、`reports/`、`output/pdf/` | v11 期末汇报、报告源码、图表和 PDF。 |
| `evaluation/` | v2 评测与 ItsDangerous v1 对照数据。 |
| `tests/`、`fixtures/`、`repro/` | 自动测试、合成测试数据、旧版冻结重建和打包回归资源。 |

本仓库从原公开仓 `486448b` 提取期末工作副本。原协作规划、成员分工记录、期中展示、Flask 旧报告与完整 Git 历史可按原版本追溯。[原始提交和成员贡献历史](https://github.com/Charlie-Yong/relore-kg-archaeologist/tree/486448b77e7905c670e049418923d9e51c2cecb2)
