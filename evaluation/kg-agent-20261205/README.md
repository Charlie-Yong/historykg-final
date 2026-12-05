# HistoryKG 阶段 2 与阶段 3 复现入口

阶段 2 使用业务源码 `361c2c6512d2`，见[阶段 2 脱敏结果](summary.json)。
阶段 3 使用锁定的业务源码 `7394335`，见[阶段 3 脱敏结果](stage3_summary.json)。
两轮使用同一套 A–E 锁定题面。阶段 3 另使用业务代码锁定后提交的[新题 F](lock-F.json)。

## 阶段 2 本地复现

1. 从独立工作区的 `../.local/frozen-itsdangerous/` 和 `../.local/frozen-blinker/` 提供两套冻结包。每套须含 `git-evidence.jsonl`。启动空的 Neo4j 5.26，仅在本机 `127.0.0.1:17687` 开放 Bolt，数据、日志和临时目录放入 `../.local/eval-stage2/neo4j/`。工作区的 `../.local/neo4j-stage2` 指向该目录。
2. 从源码根目录运行以下命令。本机百炼通道沿用业务网关的正常配置，配置中的凭据留在本机。

```bash
export PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1
stage2_python=../../01-项目仓库/.venv/bin/python
stage2_eval=evaluation/kg-agent-20261205
"$stage2_python" "$stage2_eval/prepare_stage2.py"
for group in A B C D E; do
  "$stage2_python" "$stage2_eval/run_stage2.py" "$group" || break
done
```

3. 用 `inspect_blind.py` 阅读每组的 `blind.json`，可加 `--evidence` 浏览片段。工具打印的是便于定位的摘要，争议处查看盲包中的完整引文。根据各组 lock JSON，每一评分点填写得分、直接支持它的匿名引文号与判分说明。每组的评分写到 `../.local/eval-stage2/grades/<组>.tsv`。每行依次为匿名 ID、以竖线分隔的各点判分、中文说明，三列用 Tab 分隔。每个评分点写作如 `1:E1,E2`、`0.5:E3` 或 `0:`。
4. 锁定评分表之后运行 `summarize_stage2.py`，脚本按组别密钥关联原始首答，保存各组机器回执及指标。运行 `render_report.py` 生成中文报告和总控摘要。结束后关闭隔离 Neo4j，并验证 17687 端口释放。

重复实验可以用 `--attempt` 给五组指定一个尚未使用的运行批次名。批次内每组每臂有独立账本、答案缓存和查询目录。评测停在该题的首次结果，常规模型纠错回合计入耗时、token 与费用。题面和冻结文件的 SHA-256 记录在组回执中。需要重新核对历史题面时，可在拥有课程归档的本机运行 `lock_inputs.py`。确认新生成的锁与已消费的锁哈希一致。

本机完整记录在新版工作区的 `实验记录/stage2-综合实测与消融/`，含各组匿名判分、解封、首答与引用偏移。脱敏汇总提供题号、分数、计数、费用和冻结文件哈希。

阶段 2 原版 Git 查证回执的本机备份在 `../.local/eval-stage3/stage2-git-receipts/`。
复现阶段 2 时，给旧业务源码准备独立冻结副本并装入与阶段 2 汇总哈希相同的 Git 回执。

## 阶段 3 本地复现

1. 两套冻结包使用新生成的 `git-evidence.jsonl`。原始 SourceDocument 文件沿用 A–E 冻结输入。启动空的 Neo4j 5.26，使用本机 Bolt 端口 18687。数据库、日志、SQLite 与账本放在 `../.local/eval-stage3/`。
2. 同一个 Python 3.11 环境运行 `prepare_stage2.py --stage 3`。按 A 至 F 的顺序逐组运行 `run_stage2.py <组> --stage 3`。各组保持独立在线、离线账本与模型回执，配对按题序交替先后。
3. 按上文的匿名逐点评分格式，先将各组评分保存到 `../.local/eval-stage3/grades/`，再用 `summarize_stage3.py` 解封并汇总。阶段 3 额外要求每个计分引文已由回答绑定，或由离线查证结果返回；与阶段 2 的允许范围不同，跨阶段比较需同时考虑这一更严格口径。完整独立回执在新版工作区的 `实验记录/stage3-修正复测与消融/`，脱敏汇总写入 `stage3_summary.json`。
