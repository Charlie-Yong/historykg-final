# HistoryKG 期末仓库协作说明（v13）

- 本仓库（`Charlie-Yong/historykg-final`，`main` 分支）承载复旦《知识图谱概念与技术》2026 秋第九组「GitHub 项目考古学家 / HistoryKG」的 **v13 新版图谱 Agent 脱敏主线**，完整保留早期 HistoryKG v2 / v11 的历史提交记录与基线实验口径。
- 从 [README.md](README.md) 和 [材料说明](demo/final/材料说明.md) 了解入口；在本地课程个人工作区维护时同时遵循外层 `AGENTS.md`，且仓库内 `.md` 文件严禁写入本机绝对路径。
- v13 核心架构：以 **Neo4j 5.26 显式知识图谱（9 类实体、14 类关系）** 为核心导航，结合 SQLite 标题/全文索引与便携冻结 Git 核验回执（`git-evidence.jsonl`），通过 5 个跨仓库通用本地只读工具（`historykg/query/agent_tools.py`）和结构化多步思考查证引擎（`historykg/query/agent.py`）支持「智能图谱查证（默认推荐）」「快速单轮回答」「只查证据（可离线，严格 0 模型调用）」三档模式。
- 严格守住证据防线：只读冻结原文池、Unicode 字符区间逐字核验、五级证据分层（`ClaimsToClose` ≠ `Closes` ≠ `MergedAs` ≠ `ReachableIn`；同文件定义 ≠ 本次提交改动），历史实验与新版实验独立留档不混口径。
- 成员真实姓名、学号、互评、模型凭据、完整上游 clone、私有评测、冻结彩排包与课程实名提交包严禁进入本 Git 仓库（提交与推送前须通过 `tools/check_public_privacy.py --staged --require-roster` 扫描 0 错误）。
- 开发回归：`python -m pytest -q`；涉及图谱集成测试时请使用隔离 Neo4j 端口，勿污染运行中的演示数据。原六人协作契约与开发历史可追溯到[原公开仓](https://github.com/Charlie-Yong/relore-kg-archaeologist/tree/486448b77e7905c670e049418923d9e51c2cecb2)。
