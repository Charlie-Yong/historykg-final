"""Verify sealed grades, compile Stage 3 receipts, and render the comparison."""

from historical import historical
from render_report import diagnose, metrics, score
from run_stage2 import ARMS, HERE, WORKSPACE, read, write
from summarize_stage2 import collect, measure, paired

RUNTIME = WORKSPACE / ".local" / "eval-stage3"
OUTPUT = WORKSPACE / "实验记录" / "stage3-修正复测与消融"


def point_table(details, out):
    lines = ["# 阶段 3 逐题评分表", "",
             "评分点从左到右沿用各组锁定题集的次序。完整判据、分值与证据编号见各组逐题 JSON。", "",
             "| 组 / 题 | 臂 | 各点 | 实得 / 满分 | 秒 | 步数 | 工具 | 路径 | 请求 | token | 元 | 引文 |",
             "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for row in sorted(details, key=lambda item: (item["group"], item["id"], item["arm"])):
        rating = " / ".join(f'{point["score"]:g}' for point in row["points"])
        lines.append(f'| {row["group"]}/{row["id"]} | {row["arm"]} | {rating} | '
                     f'{row["score"]:g}/{row["maximum"]:g} | {row["wall_seconds"]:.3f} | '
                     f'{row["steps"]} | {row["tools"]} | {row["neo4j_paths"]} | '
                     f'{row["new_requests"]} | {row["total_tokens"]:,} | '
                     f'{row["charge_micro_cny"]/1e6:.6f} | '
                     f'{row["valid_citations"]}/{row["checked_citations"]} |')
    (out / "逐题评分.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def index(details, result):
    lines = [
        "# 阶段 3 修正复测与消融",
        "",
        "本目录保存业务源码 `7394335` 上的 A–F 首答、匿名评分、解封回执、"
        "引用核验与汇总。阶段 2 目录保持原样，不覆盖、不回写。",
        "",
        f"- 首答：{result['totals']['questions']} 份；"
        f"通过：{result['totals']['statuses'].get('ok', 0)}；"
        f"错误：{result['totals']['statuses'].get('error', 0)}。",
        f"- 模型请求：{result['totals']['requests']}；"
        f"token：{result['totals']['tokens']:,}；"
        f"账本记费：{result['totals']['cny']:.6f} 元。",
        f"- Unicode 字符区间核验：{result['totals']['valid_citations']}/"
        f"{result['totals']['checked_citations']}。",
        "",
        "## 入口",
        "",
        "- [总控摘要](总控摘要.md) · [结构化汇总](summary.json) · "
        "[逐题评分](逐题评分.md) · [失分与延迟诊断](失分与延迟诊断.json) · "
        "[验收回执](验收.json)。",
    ]
    for group in "ABCDEF":
        lines.append(f"- {group} 组 [首答](./{group}/first-answers.json) · "
                     f"[盲包](./{group}/blind.json) · "
                     f"[评分](./{group}/blind-scores.tsv) · "
                     f"[逐点评分](./{group}/pointwise-scores.json) · "
                     f"[解封](./{group}/arm-key.json)。")
    lines += ["", "阶段 3 的评分只接受回答实际绑定或离线查证返回的引文；"
              "与阶段 2 的允许范围不同，跨阶段比较需同时考虑评分口径收紧。"]
    (OUTPUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def compile_results():
    baseline = read(HERE / "summary.json")
    revision = (RUNTIME / "source-revision.txt").read_text().strip()
    if read(HERE / "lock-F.json")["source_revision"] != revision:
        raise ValueError("F was not sealed against the evaluated business revision")
    groups, rows, details = {}, [], []
    for group in "ABCDEF":
        run, blind_hash, compact, graded = collect(group, RUNTIME, OUTPUT, "first", require_bound=True)
        section = {arm: measure([r for r in compact if r["arm"] == arm])
                   for arm in ARMS if any(r["arm"] == arm for r in compact)}
        section["audit"] = {k: run[k] for k in ("dataset_id", "frozen_files_sha256", "lock_sha256",
                                               "all_isolated", "all_citations_valid")}
        section["audit"]["blind_grades_sha256"] = blind_hash
        if group in "BC":
            section["combined"] = measure(compact)
            section["audit"]["offline_before_after"] = run["arms"]["evidence_only"]
            section["audit"]["offline_ledger_unchanged"] = run["offline_ledger_unchanged"]
        if group == "E":
            section["BL1–BL6"] = measure([r for r in compact if r["id"] not in {"BL7", "BL8"}])
            section["BL7–BL8"] = measure([r for r in compact if r["id"] in {"BL7", "BL8"}])
        groups[group] = section
        rows.extend(compact)
        details.extend(graded)
    ablation = {}
    for subset in ("A", "D", "AD", "F", "ADF"):
        selected = [r for r in rows if r["group"] in subset]
        ablation[subset] = {
            **{arm: measure([r for r in selected if r["arm"] == arm]) for arm in ARMS[:2]},
            **paired(selected),
        }
    anomalies = [r for r in details if r["score"] < r["maximum"] or r["slow"] or r["trace"]["timeouts"]]
    lost = [{k: r[k] for k in ("group", "id", "arm", "score", "maximum", "finding")}
            for r in details if r["score"] < r["maximum"]]
    result = {
        "source_revision": revision, "model": baseline["model"], "settings": baseline["settings"],
        "verification": read(RUNTIME / "acceptance.json"),
        "groups": groups, "ablation": ablation, "totals": measure(rows), "remaining_losses": lost,
        "stage2": {"source_revision": baseline["source_revision"], "groups": baseline["groups"],
                   "ablation_AD": baseline["ablation"]["AD"]},
        "historical": list(historical()),
        "per_question": sorted(rows, key=lambda r: (r["group"], r["id"], r["arm"])),
    }
    write(OUTPUT / "失分与延迟诊断.json", anomalies)
    write(OUTPUT / "summary.json", result)
    write(OUTPUT / "验收.json", result["verification"])
    write(HERE / "stage3_summary.json", result)
    point_table(details, OUTPUT)
    index(details, result)
    return result, anomalies


def render(result, anomalies):
    total, overall = result["totals"], result["ablation"]["ADF"]
    kg, text = (overall[arm] for arm in ARMS[:2])
    qa = result["verification"]
    regression = qa["regression"]
    lines = [
        "# 阶段 3 工程修正、同题复测与修后盲测",
        "",
        f"21 道配对题中，图谱 **{score(kg)}**，文本 **{score(text)}**。"
        f"图谱胜 **{len(overall['win'])}**、平 **{len(overall['tie'])}**、负 **{len(overall['loss'])}**。"
        f"图谱中位耗时 **{kg['median_s']:.3f} 秒**，文本 **{text['median_s']:.3f} 秒**。",
        "",
        f"共 {total['questions']} 份首答。"
        f"账本 {total['requests']} 次模型请求、{total['tokens']:,} token、{total['cny']:.6f} 元。"
        f"Unicode 字符区间核验 {total['valid_citations']}/{total['checked_citations']}。",
        "",
        "## 规则和工程验收",
        "",
        "- 实际读取课程工作区 `知识图谱/AGENTS.md`、`06-新版图谱Agent/AGENTS.md`、"
        "`源码/AGENTS.md`、`stage2-综合实测与消融/总控摘要.md`、"
        "`WorkBuddy/LLM 课程/AGENTS.md`，并核对图谱查证架构设计、"
        "原公开仓 AGENTS.md、课程改进清单及课堂相关段落。",
        f"- 业务代码 {result['source_revision'][:12]}。"
        f"隔离 Neo4j 5.26.0 和 PostgreSQL 回归 {regression['passed']} 通过、"
        f"{regression['skipped']} 跳过、{regression['failed']} 失败。"
        f"六人名单隐私扫描 {len(qa['privacy_tracked']['errors'])} 错误。",
        "",
        "| 修正 | 落地 |",
        "| --- | --- |",
        "| 1 · 作答与高扇出 | 移除强制关系检查。Release 显示可达提交总数、最多 5 条代表边和直接发布关系。Project 限制为单跳分页。 |",
        "| 2 · 引用解析 | 搜索返回规范 ref 和实体类型。Issue/PR 同号纠错，文件缺省用冻结默认分支，提供历史快照。 |",
        "| 3 · 可引用权威证据 | 官方 PR 状态和 GraphQL 关闭直接给引文编号。发布工具返回逐标签引文和冻结 API 完整原文分页。 |",
        "| 4 · 讨论盘点 | 统计已冻结正文、普通评论、评审、行评审，并按时序阅读。 |",
        "| 5 · Git 回执 | 逐项复核正式版、预发布和历史标签，第一父补丁开头保留完整文件变动清单。 |",
        "| 6 · 搜索与邻接 | 稀有词、多词覆盖、标题和技术符号加权，Neo4j 提供邻接提案、决策和文件计数。 |",
        "",
        "## 阶段 2、阶段 3 与历史基线",
        "",
        "| 实验、版本与用法 | 分数 | 中位秒 | 平均步数 | 工具调用 | Neo4j 路径 | 总 token | 元 | Unicode 引文 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    arms = (*ARMS, "combined", "BL1–BL6", "BL7–BL8")
    for group in "ABCDEF":
        for arm in arms:
            label = "在线与离线合计" if arm == "combined" else arm
            if arm in result["stage2"]["groups"].get(group, {}):
                lines.append(metrics(f"{group} · 阶段 2 · {label}", result["stage2"]["groups"][group][arm]))
            if arm in result["groups"][group]:
                lines.append(metrics(f"{group} · 阶段 3 · {label}", result["groups"][group][arm]))
        lines.extend(metrics(f"{group} · 历史 · {r['label']}", r)
                     for r in result["historical"] if r["group"] == group)
    lines += [
        "", "步数含最终作答轮。token 合计输入与输出，费用为账本实记。"
        "历史长横线表示相同口径数据缺失。B 的 v12.2 在线耗时含浏览器。D 历史另有 0.028523 元共同前置开销。"
        "E 历史图谱 6 题中 3 道用缓存，剩余 3 道中位 3.330 秒。F 为新题，首次对照始于阶段 3。",
        "",
        "## 同模型配对消融",
        "",
        "| 样本 | 图谱分数 | 文本分数 | 胜 / 平 / 负 | 中位秒 图谱 / 文本 | 平均步数 图谱 / 文本 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, pair in [("阶段 2 · A+D", result["stage2"]["ablation_AD"])] + [
        (f"阶段 3 · {label}", result["ablation"][subset])
        for label, subset in [("A+D", "AD"), ("F", "F"), ("A+D+F", "ADF")]
    ]:
        left, right = (pair[arm] for arm in ARMS[:2])
        count = "/".join(str(len(pair[k])) for k in ("win", "tie", "loss"))
        lines.append(f"| {label} | {score(left)} | {score(right)} | {count} | "
                     f"{left['median_s']:.3f} / {right['median_s']:.3f} | "
                     f"{left['mean_steps']:.2f} / {right['mean_steps']:.2f} |")
    lines.append("")
    for key, label in [("win", "图谱胜"), ("tie", "平"), ("loss", "图谱负")]:
        lines.append(f"- {label}（{len(overall[key])}） {'、'.join(overall[key]) or '无'}")
    lines += [
        "",
        "诚实口径：真正由答案内容差异支持的胜题是 `D/A12`。`F/F2` 的图谱胜来自文本臂"
        "在第 7 步 `ReadTimeout` 后没有合法首答，属于运行稳定性差异，不能当作图谱推理能力"
        "显著领先。其余 19 题同分；图谱中位耗时和平均步数并不占优，"
        "账本费用也受文本臂超时预留上界影响，不能把本轮小样本解释为全面的效率优势。",
    ]
    lines.extend(["", "## 离线零调用", "",
                  "| 组 | 离线题数 | 账本条数 前 → 后 | 网关探针 | SHA-256 |",
                  "| --- | ---: | ---: | ---: | --- |"])
    for group in "BC":
        section = result["groups"][group]
        ledger = section["audit"]["offline_before_after"]
        rows = [r for r in result["per_question"] if r["group"] == group and r["arm"] == "evidence_only"]
        probe_ok = all(r["isolation_ok"] and r["new_requests"] == 0 for r in rows)
        lines.append(f"| {group} | {len(rows)} | {ledger['before']['attempts']} → {ledger['after']['attempts']} | "
                     f"{'0 次' if probe_ok else '异常'} | {ledger['before']['sha256']} |")
    lines += ["", "同一模型和冻结池，两臂交替先后。文本臂可查标题、正文、API 和 Git，"
              "图谱臂另用 Neo4j。A–E 沿用锁定题面与判据，F 在生产代码提交后锁题。"
              "首答经随机编号遮蔽评测臂，逐项匹配答案和绑定原文，封存评分后解封。",
              "", "阶段 2 与阶段 3 的差异包含架构修改与更新的 Git 回执。"
              "同阶段两臂共享回执。这里报告小样本实测，单次延迟受在线模型波动影响。"]
    lines.extend(diagnose(anomalies))
    lines += ["", "## 剩余失分点", "",
              "| 组 / 题 | 臂 | 分数 | 原因 |", "| --- | --- | ---: | --- |"]
    for row in result["remaining_losses"]:
        lines.append(f'| {row["group"]}/{row["id"]} | {row["arm"]} | '
                     f'{row["score"]:g}/{row["maximum"]:g} | '
                     f'{row["finding"].replace("|", "／")} |')
    (OUTPUT / "总控摘要.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    summary, issues = compile_results()
    render(summary, issues)
