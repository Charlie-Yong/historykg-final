"""Render the Chinese report and review summary from graded Stage 2 receipts."""

import argparse
from pathlib import Path

from run_stage2 import WORKSPACE, read


def score(row):
    return f'{row["score"]:g}/{row["maximum"]:g}'


def number(value, digits=None):
    if value is None:
        return "—"
    return f"{value:,}" if digits is None else f"{value:.{digits}f}"


def metrics(label, row):
    count = row["checked_citations"]
    valid = row["valid_citations"]
    return "| " + " | ".join([
        label, score(row), number(row["median_s"], 3), number(row.get("mean_steps"), 2),
        number(row.get("tools")), number(row.get("neo4j_paths")), number(row["tokens"]),
        number(row["cny"], 6), f"{valid}/{count}（{100*valid/count:.1f}%）" if count else "—",
    ]) + " |"


def overview(data):
    pair = data["ablation"]["AD"]
    graph, text = pair["kg_agent"], pair["text_agent"]
    total = data["totals"]
    isolation = data["isolation"]
    lines = [
        "# 阶段 2 多题集实测与消融",
        "",
        f'同模型的 17 道配对题，图谱臂 **{score(graph)}**，文本臂 **{score(text)}**。'
        f'图谱臂胜 **{len(pair["win"])}** 题、平 **{len(pair["tie"])}** 题、负 **{len(pair["loss"])}** 题。'
        f'两臂中位耗时分别为 **{graph["median_s"]:.3f} 秒**和 **{text["median_s"]:.3f} 秒**。',
        "",
        f'共实测 {total["questions"]} 份首答。{isolation["offline_questions"]} 道离线题均为 0 模型调用，'
        f'每道在线题至少新增 {isolation["online_min_new_requests"]} 次请求。'
        f'网关共记录 {total["requests"]} 次请求，账本记费 {total["cny"]:.6f} 元。'
        f'按 Unicode 字符区间核验 {total["valid_citations"]}/{total["checked_citations"]} 条引文。',
        "",
        "## 实测与历史基线", "",
        "| 实验与方案 | 分数 | 中位秒 | 平均步数 | 工具调用 | 返回 Neo4j 路径 | 总 token | 元 | Unicode 引文 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for group, section in data["groups"].items():
        for arm in ("kg_agent", "text_agent", "evidence_only", "combined", "BL1–BL6", "BL7–BL8"):
            if arm in section:
                label = {"combined": "在线与离线合计"}.get(arm, arm)
                lines.append(metrics(f"{group} · {label}", section[arm]))
        lines.extend(metrics(f"{group} · {r['label']}", r) for r in data["historical"] if r["group"] == group)
    lines += [
        "", "步数计模型决策轮，含最后作答轮。工具数计实际调用次数，Neo4j 路径数计答复回执返回的路径。"
        "在线 token 为百炼返回的 prompt 与 completion 之和。费用采用账本记费，未知账单按网关规则保留上界。"
        "历史引文计数按各自留档口径，长横线表示缺少同口径数据。"
        "B 组历史在线耗时包含浏览器，C 组历史与本轮均按查询后端计时。"
        "D 组历史费用另有 0.028523 元共享前置理解。"
        "E 组历史图谱 6 题中 3 道使用答案缓存，另外 3 道的中位耗时为 3.330 秒。Codex token 含缓存输入。",
        "", "## 同模型消融逐题分布", "",
    ]
    for key, label in (("win", "图谱得分更高"), ("tie", "同分"), ("loss", "图谱得分更低")):
        ids = "、".join(pair[key]) or "无"
        lines.append(f"- {label}（{len(pair[key])} 道）  {ids}")
    lines += [
        "", "| D 组题族 | 两臂 | 得分 | 图谱胜 / 平 / 负 | 平均步数 | 中位秒 | 总 token | 元 |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for family, group in data["by_family_D"].items():
        for arm in ("kg_agent", "text_agent"):
            row = group[arm]
            wtl = "/".join(str(len(group["paired"][k])) for k in ("win", "tie", "loss"))
            lines.append(f'| {family} | {arm} | {score(row)} | {wtl} | {row["mean_steps"]:.2f} '
                         f'| {row["median_s"]:.3f} | {row["tokens"]:,} | {row["cny"]:.6f} |')
    return lines


def diagnose(rows):
    lines = ["", "## 失分与慢题", "",
             "慢题指单题端到端耗时至少 15 秒。每行保留评分原因及可定位的时延观测。", "",
             "| 组 / 题 | 评测臂 | 分数 | 秒 | 根因与观察 |",
             "| --- | --- | ---: | ---: | --- |"]
    for row in rows:
        trace = row["trace"]
        note = row["finding"].replace("|", "／")
        errors = "、".join(dict.fromkeys(trace["attempt_errors"])).replace("|", "／")
        if row["slow"] or trace["timeouts"]:
            note += (f'。网关累计 {trace["gateway_ms"]/1000:.2f} 秒，最长一次 '
                     f'{trace["longest_gateway_ms"]/1000:.2f} 秒，本地工具累计 {trace["tool_ms"]/1000:.2f} 秒。'
                     f'共 {row["steps"]} 步、{row["new_requests"]} 次新请求')
            if errors:
                note += f'。网关记录 {errors}'
        lines.append(f'| {row["group"]}/{row["id"]} | {row["arm"]} | {score(row)} '
                     f'| {row["wall_seconds"]:.3f} | {note} |')
    if not any(row["trace"]["timeouts"] for row in rows):
        lines += ["", "网关回执中未记录请求超时。"]
    return lines


def method(data):
    lines = [
        "", "## 规则与评测方法", "",
        "- 读取了知识图谱课程个人工作区 AGENTS.md、06-新版图谱Agent/AGENTS.md、"
        "方案与设计/01-图谱赋能LLM查证架构设计.md、源码/AGENTS.md。"
        "另核对课程项目说明、两次课堂记录的相关段落及期末改进清单。",
        f'- 使用源码提交 {data["source_revision"][:12]}、Neo4j 5.26、隔离 SQLite、'
        "bailian/deepseek-v4.1-flash-1017、低思考档和余额模式。"
        "从生产查询入口计时。准备、导入、评分和落盘另计。同一题内两臂按题序交替先后，所有题串行运行。",
        "- 两臂使用相同的冻结来源、模型和轮数上限。文本臂可用标题和正文搜索、官方记录、Git 回执及发布清单。"
        "图谱臂另用 Neo4j 实体检索和关系路径；阶段 2 保留关系检查约束，阶段 3 已移除强制门槛，"
        "改由提示词引导模型按需核对。",
        "- A、D 首答用随机编号遮盖评测臂，先按原判据和匿名证据锁定分数，再关联评测臂。"
        "事实与答复所引冻结原文均须通过。历史允许半分的题，半分也须有直接证据。由同一评审按匿名材料完成一次判分。"
        "B、C 离线题按返回的提案及官方状态原文判分。C 套逐点文字按原题、历史逐题解释和分值转录。",
        "- B、C 每道离线题前后都读取独立 SQLite 账本的 SHA-256、记录条数及边车文件，"
        "调用入口探针亦保持 0 次。所有答复逐字比对冻结源文及哈希，覆盖结论引文和返回的路径原文。",
        "- D 组基础冻结来源哈希与历史相同，便携 Git 回执是阶段一重做的版本，正式版核对收录正式发布。"
        "D 的相对历史提升同时受到新回执和多轮查证影响。同模型配对两臂使用完全相同的新回执。",
        "- E 的新增两道自然中文题基于冻结记录先锁定。BL7 验证 GraphQL 官方关闭到合并和补丁，"
        "BL8 验证删除改动的正式版边界。两道题属于冻结事实验证样例。",
        "", "## 离线账本", "",
        "| 实验 | 首题前条数 | 末题后条数 | 前后 SHA-256 |",
        "| --- | ---: | ---: | --- |",
    ]
    for group in "BC":
        ledger = data["groups"][group]["audit"]["offline_before_after"]
        before, after = ledger["before"], ledger["after"]
        if before["sha256"] == after["sha256"]:
            sha = before["sha256"]
        else:
            sha = f'{before["sha256"]} → {after["sha256"]}'
        lines.append(f'| {group} | {before["attempts"]} | {after["attempts"]} | {sha} |')
    return lines



def point_table(out):
    lines = ["# 阶段 2 逐题评分表", "",
             "评分点从左到右沿用各组锁定题集的次序。完整判据、分值与证据编号见各组逐点 JSON。", "",
             "| 组 / 题 | 臂 | 各点 | 实得 / 满分 | 秒 | 步数 | 工具 | 路径 | 请求 | token | 元 | 引文 |",
             "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for group in "ABCDE":
        for row in read(out / group / "pointwise-scores.json")["rows"]:
            rating = " / ".join(f'{p["score"]:g}' for p in row["points"])
            lines.append(f'| {group}/{row["id"]} | {row["arm"]} | {rating} | {score(row)} | '
                         f'{row["wall_seconds"]:.3f} | {row["steps"]} | {row["tools"]} | {row["neo4j_paths"]} | '
                         f'{row["new_requests"]} | {row["total_tokens"]:,} | '
                         f'{row["charge_micro_cny"]/1e6:.6f} | '
                         f'{row["valid_citations"]}/{row["checked_citations"]} |')
    (out / "逐题评分.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=WORKSPACE / "实验记录" / "stage2-综合实测与消融")
    parser.add_argument("--review-summary", type=Path, default=WORKSPACE / ".local/outputs/stage2_summary.md")
    args = parser.parse_args()
    data = read(args.out / "summary.json")
    anomalies = read(args.out / "失分与延迟诊断.json")
    lines = overview(data)
    observations = args.out / "重点复核.md"
    if observations.exists():
        lines.extend(["", observations.read_text(encoding="utf-8").strip()])
    lines.extend(diagnose(anomalies) + method(data))
    result = "\n".join(lines) + "\n"
    point_table(args.out)
    links = ["", "## 原始回执与复现", "",
             "- [全部组别的结构化汇总](summary.json) · [逐题评分](逐题评分.md) · [失分与延迟诊断](失分与延迟诊断.json)。"]
    for group in "ABCDE":
        links.append(f"- {group} 组 [首答](./{group}/first-answers.json) · "
                     f"[引文核验](./{group}/citation-audit.json) · "
                     f"[逐点评分](./{group}/pointwise-scores.json) · "
                     f"[盲包](./{group}/blind.json) · [解封](./{group}/arm-key.json)。")
    links += ["- [Blinker 官方链路核验](Blinker-官方链路核验.json) · [收尾验收](验收.json)。",
              "- [复现脚本及脱敏汇总](../../源码/evaluation/kg-agent-20261205/README.md)。"]
    (args.out / "README.md").write_text(result + "\n".join(links) + "\n", encoding="utf-8")
    (args.out / "总控摘要.md").write_text(result, encoding="utf-8")
    args.review_summary.parent.mkdir(parents=True, exist_ok=True)
    args.review_summary.write_text(result, encoding="utf-8")


if __name__ == "__main__":
    main()
