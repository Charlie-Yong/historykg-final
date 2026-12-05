"""Render only facts already present in the public query response."""

from __future__ import annotations

import re
from html import escape

import altair as alt

from historykg.query.retrieval import NUMBER_PATTERN, github_object_references

MODE_LABELS = {
    "kg_agent": "智能图谱查证",
    "fast": "快速单轮回答",
    "evidence_only": "只查证据（可离线）",
    "evidence": "只查证据（可离线）",
    "text_agent": "文本对照查证",
    "deep": "深度回答（旧版）",
}
TOOL_LABELS = {
    "search_graph": "搜图谱目录",
    "inspect_graph_entity": "沿 Neo4j 查关系",
    "read_source": "精读完整原文",
    "check_git_evidence": "核验 Git 版本与补丁",
    "list_project_inventory": "盘点版本/文件树",
}
EVIDENCE_LEVELS = ("官方API", "Git实证", "AST静态", "文本声称", "LLM抽取")
EVIDENCE_COLORS = {
    "官方API": ("#E7F3FF", "#175CD3"),
    "Git实证": ("#E7F8F5", "#087A6B"),
    "AST静态": ("#F1EDFF", "#6941C6"),
    "文本声称": ("#FFF4E5", "#B54708"),
    "LLM抽取": ("#F2F4F7", "#475467"),
}
SOURCE_LEVELS = {
    "api_response": "官方API",
    "git_output": "Git实证",
    "commit_message": "Git实证",
    "code": "Git实证",
    "issue_body": "文本声称",
    "pr_body": "文本声称",
    "comment": "文本声称",
    "review": "文本声称",
    "review_comment": "文本声称",
    "release_note": "文本声称",
}
SOURCE_KIND_NAMES = {
    "api_response": "官方 API 响应",
    "git_output": "冻结 Git 输出",
    "commit_message": "提交说明",
    "code": "冻结源码",
    "issue_body": "Issue 原文",
    "pr_body": "PR 原文",
    "comment": "讨论评论",
    "review": "评审意见",
    "review_comment": "行内评审",
    "release_note": "发布说明",
}
RELATION_LEVELS = {
    "Closes": "官方API",
    "MergedAs": "官方API",
    "HasRelease": "官方API",
    "Authored": "官方API",
    "Merged": "官方API",
    "Touches": "Git实证",
    "ReachableIn": "Git实证",
    "ChangesTo": "Git实证",
    "Defines": "AST静态",
    "Imports": "AST静态",
    "ClaimsToClose": "文本声称",
    "MentionsPR": "文本声称",
    "ABOUT": "LLM抽取",
    "EVIDENCED_BY": "LLM抽取",
}

NODE_TYPES = {
    "Project": ("项目", "#32627A"),
    "Issue": ("Issue", "#8256B0"),
    "PullRequest": ("PR", "#007B70"),
    "Commit": ("提交", "#3266AB"),
    "File": ("文件", "#9C5F28"),
    "Function": ("函数", "#57753B"),
    "Release": ("版本", "#A54D67"),
    "Developer": ("开发者", "#376E87"),
    "Decision": ("决定", "#716633"),
    "SourceDocument": ("原文", "#536F78"),
}
RELATION_NAMES = {
    "HasRelease": "发布版本", "ClaimsToClose": "声明关闭", "Closes": "关闭",
    "MergedAs": "合并为", "Authored": "创建", "Merged": "合并", "Touches": "修改文件",
    "Defines": "定义", "ReachableIn": "可达于版本", "MentionsPR": "提到 PR",
    "ChangesTo": "演变为", "Imports": "导入", "ABOUT": "涉及", "EVIDENCED_BY": "由原文支持",
}


def mode_label(mode, *, replay=False):
    if replay and mode not in MODE_LABELS:
        return "冻结结果回放"
    return MODE_LABELS.get(mode or "", "默认图谱查证")


def duration_text(value):
    if value is None:
        return "未记录"
    try:
        milliseconds = float(value)
    except (TypeError, ValueError):
        return "未记录"
    if milliseconds >= 1000:
        return f"{milliseconds / 1000:.1f} 秒"
    return f"{milliseconds:.0f} ms"


def relation_evidence_levels(paths):
    """Map relation evidence ids to the five public evidence-strength labels."""
    by_evidence = {}
    for path in paths or ():
        for relation in path.get("relations", []) or ():
            level = RELATION_LEVELS.get(relation.get("type"))
            if level is None:
                continue
            for evidence_id in relation.get("evidence_ids", []) or ():
                by_evidence.setdefault(evidence_id, set()).add(level)
    return by_evidence


def evidence_levels(item, relation_levels=None):
    levels = set((relation_levels or {}).get(item.get("evidence_id"), ()))
    source_kind = item.get("source_kind") or item.get("kind")
    if source_kind in SOURCE_LEVELS:
        levels.add(SOURCE_LEVELS[source_kind])
    quote = item.get("quote") or ""
    url = item.get("url") or ""
    if not levels:
        if url.startswith("https://api.github.com/") or "api.github.com/graphql" in url:
            levels.add("官方API")
        elif quote.startswith("diff --git ") or "变更文件清单（git " in quote:
            levels.add("Git实证")
        elif item.get("context_note") in {
            "issue_body", "pr_body", "comment", "review", "review_comment",
        }:
            levels.add("文本声称")
    return tuple(level for level in EVIDENCE_LEVELS if level in levels)


def evidence_badge_text(item, relation_levels=None):
    return " ".join(f"[{level}]" for level in evidence_levels(item, relation_levels))


def evidence_badge_html(item, relation_levels=None):
    badges = []
    for level in evidence_levels(item, relation_levels):
        background, color = EVIDENCE_COLORS[level]
        badges.append(
            f'<span style="display:inline-block;margin:0 6px 6px 0;padding:2px 8px;'
            f'border-radius:999px;background:{background};color:{color};font-size:12px;'
            f'font-weight:650">{escape(level)}</span>'
        )
    return "".join(badges)


def source_kind_label(item):
    kind = item.get("source_kind") or item.get("kind")
    return SOURCE_KIND_NAMES.get(kind, "冻结原文")


def source_ref_label(item):
    url = item.get("url") or ""
    match = re.search(r"github\.com/repos/[^/]+/[^/]+/pulls/(\d+)", url)
    if match:
        return f"PR #{match.group(1)}"
    match = re.search(r"github\.com/repos/[^/]+/[^/]+/issues/(\d+)", url)
    if match:
        return f"Issue #{match.group(1)}"
    match = re.search(r"github\.com/[^/]+/[^/]+/pull/(\d+)", url)
    if match:
        return f"PR #{match.group(1)}"
    match = re.search(r"github\.com/[^/]+/[^/]+/issues/(\d+)", url)
    if match:
        return f"Issue #{match.group(1)}"
    match = re.search(r"github\.com/[^/]+/[^/]+/commit/([0-9a-fA-F]+)", url)
    if match:
        return f"提交 {match.group(1)[:12]}"
    if re.search(r"github\.com/repos/[^/]+/[^/]+/releases", url):
        return "正式版清单"
    return ""


def evidence_card_label(item):
    source = source_kind_label(item)
    ref = source_ref_label(item)
    return f"{ref} · {source}" if ref else source


def tool_argument_text(tool, args):
    args = args or {}
    if args.get("continuation"):
        return "续读上一页"
    names = {
        "queries": "关键词",
        "kinds": "类型",
        "entity_refs": "实体",
        "targets": "目标",
        "scope": "范围",
        "pattern": "筛选",
        "depth": "深度",
        "limit": "上限",
        "include_patch": "含补丁",
        "max_chars_per_target": "每项字符",
    }
    parts = []
    for key in (
        "queries", "entity_refs", "targets", "scope", "pattern", "kinds",
        "depth", "limit", "include_patch", "max_chars_per_target",
    ):
        if key not in args:
            continue
        value = args[key]
        if isinstance(value, (list, tuple)):
            shown = "、".join(str(item) for item in value[:3])
            if len(value) > 3:
                shown += f" 等 {len(value)} 项"
        else:
            shown = str(value)
        if len(shown) > 96:
            shown = shown[:93] + "…"
        parts.append(f"{names.get(key, key)}：{shown}")
    return " · ".join(parts) or "无额外参数"


def label(entity, fallback):
    props = entity.get("properties", {})
    if entity.get("type") in {"Issue", "PullRequest"} and props.get("number") is not None:
        number = f"#{props['number']}"
        return f"{number} {props['title']}" if props.get("title") else number
    if entity.get("type") == "Commit" and (sha := props.get("sha")):
        return str(sha)[:12]
    return str(entity.get("display_name") or props.get("qualified_name") or props.get("title")
               or props.get("path") or props.get("tag") or props.get("login")
               or props.get("statement") or entity.get("key") or fallback)


def path_evidence(path):
    return set(path.get("evidence_ids", [])) | {
        eid for edge in path.get("relations", []) for eid in edge.get("evidence_ids", [])
    }


def focus_lookup_paths(paths, request, *, focus_ids=()):
    """Keep paths through explicit GitHub objects or inferred lookup seeds."""
    question = request.get("question") or ""
    numbers = {a or b for a, b in NUMBER_PATTERN.findall(question)}
    numbers.update(str(ref["number"]) for ref in github_object_references(question))
    seed_ids = set(request.get("seed_ids") or ())
    if numbers or seed_ids:
        return [
            path for path in paths
            if seed_ids.intersection(path.get("entity_ids", []))
            or any(entity.get("type") in {"Issue", "PullRequest"}
                   and str(entity.get("properties", {}).get("number")) in numbers
                   for entity in path.get("entities", []))
        ]
    inferred = set(focus_ids or ())
    if inferred:
        matched = [
            path for path in paths if inferred.intersection(path.get("entity_ids", []))
        ]
        if matched:
            return matched
    return paths


def ordered_paths(paths, claims, evidence=()):
    if not claims:
        return sorted(paths, key=lambda path: not bool(path.get("relations")))
    claim_refs = [set(claim.get("evidence_ids", [])) for claim in claims]
    cited = set().union(*claim_refs)
    by_id = {item["evidence_id"]: item["source_id"] for item in evidence}
    claim_sources = [{by_id[eid] for eid in refs if eid in by_id} for refs in claim_refs]

    def score(path):
        related = path_evidence(path)
        related_sources = {by_id[eid] for eid in related if eid in by_id}
        related_sources.update(e.get("properties", {}).get("source_id")
                               for e in path.get("entities", []))
        covered = sum(
            bool(related & refs or related_sources & sources)
            for refs, sources in zip(claim_refs, claim_sources, strict=True)
        )
        return (
            not bool(path.get("relations")), -covered,
            -len(related & cited), -len(path.get("relation_ids", [])),
        )

    return sorted(paths, key=score)


def chain_rows(path):
    """Place nodes in traversal order but derive arrows from the original edge endpoints."""
    entities = {ent["id"]: ent for ent in path.get("entities", [])}
    ids = path.get("entity_ids") or []
    positions = {identity: index * 2 for index, identity in enumerate(ids)}
    nodes = []
    for identity, row in positions.items():
        entity = entities.get(identity, {})
        name, color = NODE_TYPES.get(entity.get("type"), ("实体", "#64748B"))
        nodes.append({"row": row, "name": label(entity, identity), "type": name, "color": color})
    edges = []
    for rel in path.get("relations", []):
        start = positions.get(rel["from_id"])
        end = positions.get(rel["to_id"])
        if start is None or end is None or abs(end - start) != 2:
            continue
        edges.append({"start": start, "end": end, "middle": (start + end) / 2,
                      "arrow": end - (0.36 if end > start else -0.36),
                      "direction": "triangle-down" if end > start else "triangle-up",
                      "name": RELATION_NAMES.get(rel["type"], rel["type"]),
                      "type": rel["type"], "from": label(entities.get(rel["from_id"], {}),
                                                        rel["from_id"]),
                      "to": label(entities.get(rel["to_id"], {}), rel["to_id"])})
    return nodes, edges


def chain_chart(path):
    nodes, edges = chain_rows(path)
    if not nodes or not edges:
        return None
    domain = [nodes[-1]["row"] + 0.6, -0.6]

    def y(field):
        return alt.Y(field=field, type="quantitative", axis=None, scale=alt.Scale(domain=domain))

    ndata = alt.Data(values=nodes)
    edata = alt.Data(values=edges)
    rail = alt.Chart(edata).mark_rule(color="#8DA9B5", strokeWidth=2).encode(
        x=alt.value(22), y=y("start"), y2=alt.Y2("end:Q"),
        tooltip=[alt.Tooltip("type:N", title="关系"), alt.Tooltip("from:N", title="起点"),
                 alt.Tooltip("to:N", title="终点")],
    )
    arrows = alt.Chart(edata).mark_point(filled=True, size=92, color="#537F91").encode(
        x=alt.value(22), y=y("arrow"), shape=alt.Shape("direction:N", scale=None, legend=None),
    )
    dots = alt.Chart(ndata).mark_circle(size=225, opacity=1).encode(
        x=alt.value(22), y=y("row"), color=alt.Color("color:N", scale=None, legend=None),
        tooltip=[alt.Tooltip("type:N", title="类型"), alt.Tooltip("name:N", title="实体")],
    )
    names = alt.Chart(ndata).mark_text(
        align="left", dy=6, fontSize=13, fontWeight="bold", limit=285, color="#163B50",
    ).encode(x=alt.value(44), y=y("row"), text="name:N",
             tooltip=[alt.Tooltip("name:N", title="实体")])
    types = alt.Chart(ndata).mark_text(
        align="left", dy=-9, fontSize=10, fontWeight="bold",
    ).encode(x=alt.value(44), y=y("row"), text="type:N",
             color=alt.Color("color:N", scale=None, legend=None))
    edge_names = alt.Chart(edata).mark_text(
        align="left", color="#517283", fontSize=11, limit=245,
    ).encode(x=alt.value(44), y=y("middle"), text="name:N",
             tooltip=[alt.Tooltip("type:N", title="关系"), alt.Tooltip("from:N", title="起点"),
                      alt.Tooltip("to:N", title="终点")])
    return (
        (rail + arrows + dots + types + names + edge_names)
        .properties(height=max(140, 64 * len(nodes)), background="#F1F8FA")
        .configure_view(stroke=None)
    )
