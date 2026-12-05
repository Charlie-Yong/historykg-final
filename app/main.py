"""Run from repository root: python -m streamlit run app/main.py."""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from pathlib import Path

import streamlit as st
from pydantic import ValidationError

from app import backend
from app.visuals import (
    RELATION_LEVELS,
    RELATION_NAMES,
    TOOL_LABELS,
    chain_chart,
    duration_text,
    evidence_badge_html,
    evidence_badge_text,
    evidence_card_label,
    focus_lookup_paths,
    label,
    mode_label,
    ordered_paths,
    path_evidence,
    relation_evidence_levels,
    tool_argument_text,
)
from historykg.contracts import STAGES, BuildJob_v1, QueryResult_v1

STAGE_NAMES = dict(zip(STAGES, ["发现仓库", "采集讨论", "分析代码与版本", "抽取决定与理由",
                              "校验原文和关系", "建立检索与图谱"], strict=True))
STATUS_NAMES = {"queued": "等待构建", "running": "正在构建", "ready": "已就绪",
                "partial": "部分资料可查询", "failed": "构建失败", "unsupported": "暂不支持",
                "blocked": "构建暂停"}


def show_gaps(gaps, *, instance, full_history=False):
    if gaps:
        with st.expander(f"覆盖缺口与限制（{len(gaps)}）", expanded=True):
            reasons = Counter(g.get("reason", "其他记录") for g in gaps if isinstance(g, dict))
            names = {"explicit_reference_over_limit": "关联讨论超出本次采集上限",
                     "external_project": "涉及其他项目", "out_of_scope": "超出本次范围",
                     "issue_timeline_unread": "Issue事件记录未完整读取",
                     "release_reachability_unknown": "尚未确认提交可达的版本",
                     "external_or_unresolved": "外部依赖或尚未解析的导入",
                     "import_target_not_collected": "未采集的导入目标文件",
                     "unresolved_subject": "主体尚未唯一确定",
                     "ast_parse_failed": "历史源码未通过静态解析",
                     "explicit_reference_unavailable": "本次公开清单未包含引用编号"}
            if full_history:
                names["explicit_reference_over_limit"] = names["explicit_reference_unavailable"]
            for reason, count in reasons.items():
                st.write(f"{names.get(reason, reason)}：{count} 项")
            for gap in gaps:
                if isinstance(gap, str):
                    st.write(gap)
            if reasons:
                with st.expander("逐项缺口详情", key=f"{instance}gaps", on_change="rerun") as panel:
                    if panel.open:
                        details = [g for g in gaps if isinstance(g, dict)]
                        if len(details) > 50:
                            reason = st.selectbox(
                                "按原因筛选", [None, *sorted(reasons)],
                                format_func=lambda r: names.get(r, r) if r else "全部",
                                key=f"{instance}gap-filter",
                            )
                            visible = [g for g in details if reason is None
                                       or g.get("reason", "其他记录") == reason]
                            st.caption(f"显示前 {min(50, len(visible))} 项，共 {len(visible)} 项")
                            st.download_button(
                                "下载全部缺口记录", json.dumps(details, ensure_ascii=False),
                                file_name="historykg-gaps.json", mime="application/json",
                                key=f"{instance}gap-download", on_click="ignore",
                            )
                            details = visible[:50]
                        st.json(details, expanded=False)


def show_evidence_details(item, relation_levels):
    badges = evidence_badge_html(item, relation_levels)
    if badges:
        st.markdown(badges, unsafe_allow_html=True)
    if item.get("url"):
        st.markdown(f"原始来源：{item['url']}")
    st.code(item["quote"], language=None, wrap_lines=True)
    if item.get("context_note"):
        st.caption(f"上下文：{item['context_note']}")
    if item.get("url"):
        st.link_button("打开 GitHub 原始来源", item["url"])
    if item.get("detail_url") and item["detail_url"] != item.get("url"):
        st.link_button("核对对应的版本或提交", item["detail_url"])
    st.caption(f"逐字区间 [{item['start']}, {item['end']}) · Unicode 字符")
    if item.get("author") or item.get("time"):
        st.caption(f"作者：{item.get('author') or '未知'} · "
                   f"时间：{item.get('time') or '未知'}")
    st.caption(f"证据编号：{item['evidence_id']} · 来源编号：{item['source_id']}")
    st.caption(f"冻结数据版本：{item['dataset_id']}")


def show_evidence(evidence, *, title="补充原文证据", anchor_prefix="",
                  relation_levels=None, anchors_shown=None):
    if not evidence:
        return
    anchors_shown = anchors_shown if anchors_shown is not None else set()
    with st.expander(f"{title}（{len(evidence)}）", expanded=False):
        rows = list(enumerate(evidence, 1))
        if len(rows) > 20:
            selected = st.selectbox(
                "查看其余证据", [None, *[number for number, _ in rows]],
                format_func=lambda n: f"证据 {n}" if n else "请选择",
                key=f"{anchor_prefix}extra-evidence",
            )
            rows = rows if selected is None else [(selected, evidence[selected - 1])]
        for number, item in rows:
            if number not in anchors_shown:
                st.markdown(f'<a id="{anchor_prefix}evidence-{number}"></a>',
                            unsafe_allow_html=True)
                anchors_shown.add(number)
            badge = evidence_badge_text(item, relation_levels) or "[冻结原文]"
            with st.expander(
                f"证据 {number} · {badge} · {evidence_card_label(item)}", expanded=number == 1
            ):
                show_evidence_details(item, relation_levels)


def show_claim_evidence(ids, evidence_index, evidence_by_id, relation_levels,
                        anchor_prefix, anchors_shown):
    visible = [evidence_index[eid] for eid in dict.fromkeys(ids) if eid in evidence_index]
    if not visible:
        st.caption("未返回可定位证据")
        return
    links = evidence_links(ids, evidence_index, anchor_prefix)
    if links:
        st.markdown(links)
    for number in visible:
        if number not in anchors_shown:
            st.markdown(f'<a id="{anchor_prefix}evidence-{number}"></a>',
                        unsafe_allow_html=True)
            anchors_shown.add(number)
        item = evidence_by_id[evidence_index_inverse(evidence_index, number)]
        badge = evidence_badge_text(item, relation_levels) or "[冻结原文]"
        with st.expander(
            f"展开证据 {number} · {badge} · {evidence_card_label(item)}", expanded=False
        ):
            show_evidence_details(item, relation_levels)


def evidence_index_inverse(evidence_index, number):
    return next(eid for eid, value in evidence_index.items() if value == number)


def show_git_checks(checks, evidence_by_id, evidence_index, relation_levels):
    if not checks:
        return []
    cited = []
    with st.expander(f"候选提交的 Git 核验（{len(checks)} 项）", expanded=False):
        st.caption("逐项核对正式版包含关系与实际补丁；下面是冻结 Git 输出中的原文。")
        for number, check in enumerate(checks, 1):
            evidence_id = check["evidence_id"]
            item = evidence_by_id.get(evidence_id)
            if item is None:
                st.caption(f"核验 {number:02d}：{check.get('summary') or '证据不可用'}")
                continue
            cited.append(evidence_id)
            badge = evidence_badge_text(item, relation_levels) or "[Git实证]"
            st.markdown(f"**核验 {number:02d} · {badge}**")
            st.caption(check.get("summary") or "冻结 Git 核验")
            quote = item.get("quote") or ""
            language = "diff" if "diff --git " in quote else "text"
            with st.expander(
                f"展开逐行补丁 / 正式版核验原文 · 证据 {evidence_index[evidence_id]}",
                expanded=number == 1,
            ):
                st.code(quote, language=language, line_numbers=True, wrap_lines=False)
                st.caption(
                    f"逐字区间 [{item['start']}, {item['end']}) · Unicode 字符"
                )
                if item.get("url"):
                    st.link_button("打开 GitHub 原始来源", item["url"])
    return cited


def show_investigation_trace(value):
    trace = value.get("investigation_trace") or []
    if not trace:
        return
    tool_rounds = sum(bool(row.get("tool_calls")) for row in trace)
    with st.expander(
        f"查证轨迹（图谱导航过程）· {len(trace)} 步 / {tool_rounds} 轮工具",
        expanded=False,
    ):
        st.caption("每一步都是模型在本机只读工具上的实际操作；路径与原文均来自冻结数据。")
        for row in trace:
            step = row.get("step", "?")
            title = row.get("thought_summary") or (
                "整理并逐字核验答案" if not row.get("tool_calls") else "继续查证"
            )
            with st.container(border=True):
                st.markdown(f"**第 {step} 步** · {title}")
                calls = row.get("tool_calls") or []
                if not calls:
                    st.caption("本轮未调用工具，仅整理已读证据。")
                for call in calls:
                    tool = call.get("tool", "")
                    args = tool_argument_text(tool, call.get("args") or {})
                    st.markdown(
                        f"`{TOOL_LABELS.get(tool, tool)}` · `{tool}`  "
                        f"<span style='color:#667085'>{args}</span>",
                        unsafe_allow_html=True,
                    )
                    tool_bits = [f"工具耗时 {duration_text(call.get('duration_ms'))}"]
                    if call.get("entities"):
                        tool_bits.append(f"实体 {call['entities']}")
                    if call.get("paths"):
                        tool_bits.append(f"路径 {call['paths']}")
                    if call.get("passages"):
                        tool_bits.append(f"可见原文 {call['passages']}")
                    if call.get("error"):
                        tool_bits.append(f"错误：{call['error']}")
                    st.caption(" · ".join(tool_bits))
                st.caption(
                    f"Neo4j 路径 {row.get('paths', 0)} 条"
                    f" · 新增冻结原文 {row.get('new_evidence', 0)} 段"
                    f" · 单步总耗时 {duration_text(row.get('duration_ms'))}"
                )


def show_telemetry(value, *, evidence_only, instance="live"):
    filters = value["query"].get("filters") or {}
    requested_mode = filters.get("answer_mode")
    display_mode = mode_label(requested_mode, replay=instance.startswith("replay-"))
    trace = value.get("investigation_trace") or []
    if trace:
        steps = len(trace)
    elif requested_mode == "fast":
        steps = 1
    else:
        steps = 0
    cited = {
        evidence_id
        for claim in value.get("claims", [])
        for evidence_id in claim.get("evidence_ids", [])
    }
    if not cited:
        cited.update(value.get("lookup_evidence_ids") or [])
    if not cited and not value.get("claims"):
        cited.update(item["evidence_id"] for item in value.get("evidence", []))
    usage = value.get("usage") or {}
    calls = 0 if evidence_only else int(
        usage.get("new_requests", usage.get("actual_requests", 0)) or 0
    )
    total = (value.get("timings_ms") or {}).get("total")
    if total is None and trace:
        total = sum(float(row.get("duration_ms") or 0) for row in trace)
    columns = st.columns([1.85, 1.0, 0.9, 1.0, 1.0, 1.35], gap="small")
    columns[0].metric("当前模式", display_mode)
    columns[1].metric("总耗时", duration_text(total))
    columns[2].metric("查证步数", f"{steps} 步")
    columns[3].metric("Neo4j 关系路径", f"{len(value.get('paths', []))} 条")
    columns[4].metric("逐字校验引文", f"{len(cited)} 条")
    if evidence_only:
        columns[5].metric("新增模型调用", "0 次模型调用",
                          "离线严格零调用", delta_color="off")
    else:
        columns[5].metric("新增模型调用", f"{calls} 次")
    if evidence_only:
        st.caption(
            "离线「只查证据」：0 次模型调用；仅查本机 Neo4j 与冻结原文，未访问模型网关。"
        )


def evidence_links(ids, evidence_index, anchor_prefix):
    return "、".join(
        f"[证据 {evidence_index[eid]}](#{anchor_prefix}evidence-{evidence_index[eid]})"
        for eid in dict.fromkeys(ids) if eid in evidence_index
    )


def show_relation_card(value, evidence_index, anchor_prefix, relation_levels):
    kind = value["query"].get("kind")
    filters = value["query"].get("filters") or {}
    requested_mode = filters.get("answer_mode")
    title = (
        "文件依赖图"
        if kind == "dependencies"
        else "版本变化关系"
        if kind == "compare"
        else "Neo4j 关系路径图"
    )
    st.subheader(title)
    paths = ordered_paths(value["paths"], value["claims"], value["evidence"])
    if not paths:
        st.caption("本次查询没有返回可展示的 Neo4j 关系路径。")
        return []
    st.caption(
        f"{len(paths)} 条可查看的显式图谱路径 · 箭头表示原始关系方向"
        + (" · 离线查证" if requested_mode in {"evidence", "evidence_only"} else "")
    )
    index = 0
    if len(paths) > 1:
        index = st.selectbox("选择关系链", range(len(paths)),
                             format_func=lambda i: f"关系链 {i + 1} · "
                             f"{len(paths[i].get('relation_ids', []))} 条关系",
                             key=f"{anchor_prefix}path")
    path = paths[index]
    if value["claims"]:
        related = path_evidence(path)
        cited = {eid for claim in value["claims"] for eid in claim.get("evidence_ids", [])}
        by_id = {item["evidence_id"]: item["source_id"] for item in value["evidence"]}
        if related & cited:
            st.caption("这条链包含答案直接引用的证据。")
        elif {by_id[e] for e in related if e in by_id} & {by_id[e] for e in cited if e in by_id}:
            st.caption("这条链与答案引用了同一份原文，引用段落可能不同。")
        else:
            st.caption("这条链展示已知关联。答案依据请查看结论卡片的引用。")
    chart = chain_chart(path)
    if chart is not None:
        st.altair_chart(chart, width="stretch", theme=None,
                        key=f"{anchor_prefix}chain-{index}", alt="知识图谱关系链")
    entities = {entity["id"]: entity for entity in path.get("entities", [])}
    all_evidence = []
    for relation in path.get("relations", []):
        left, right = relation["from_id"], relation["to_id"]
        kind = relation["type"]
        st.write(f"{label(entities.get(left, {}), left)} → **{RELATION_NAMES.get(kind, kind)}**"
                 f" → {label(entities.get(right, {}), right)}")
        strength = RELATION_LEVELS.get(kind, "图谱关系")
        citations = evidence_links(relation.get("evidence_ids", []), evidence_index, anchor_prefix)
        st.markdown(
            f"`{kind}` · [{strength}] · {citations}" if citations else f"`{kind}` · [{strength}]"
        )
        all_evidence.extend(relation.get("evidence_ids", []))
    if not path.get("relations"):
        st.caption("这条旧记录仅提供实体顺序，未提供关系方向和名称。")
        st.write(" · ".join(label(entities.get(e, {}), e) for e in path.get("entity_ids", [])))
    return all_evidence


def show_timeline(value, evidence_index, anchor_prefix):
    timeline = sorted(value.get("timeline", []),
                      key=lambda event: (event.get("occurred_at") or "", event["id"]))
    if not timeline:
        return []
    st.subheader("项目演化时间线")
    st.caption(f"按事件时间排序 · {len(timeline)} 个事件")
    page_size = 12
    page = 0
    if len(timeline) > page_size:
        page = st.selectbox("事件区间", range((len(timeline) + page_size - 1) // page_size),
                            format_func=lambda p: f"{p * page_size + 1}–"
                            f"{min((p + 1) * page_size, len(timeline))} / {len(timeline)}",
                            key=f"{anchor_prefix}timeline-page")
    events = timeline[page * page_size:(page + 1) * page_size]
    entities = {e["id"]: e for path in value["paths"] for e in path.get("entities", [])}
    entities.update({e["id"]: e for e in value.get("timeline_entities", [])})
    rows = []
    ids = []
    for event in events:
        left, right = event["from_id"], event["to_id"]
        ids.extend(event["evidence_ids"])
        rows.append({
            "时间": event["occurred_at"], "事件类型": event["type"],
            "起点": label(entities.get(left, {}), left),
            "终点": label(entities.get(right, {}), right),
            "证据": "、".join(str(evidence_index[eid]) for eid in event["evidence_ids"]
                            if eid in evidence_index),
        })
    st.table(rows)
    links = evidence_links(ids, evidence_index, anchor_prefix)
    if links:
        st.markdown(links)
    return ids


def show_result(result, *, instance="live", full_history=False):
    value = QueryResult_v1.model_validate(result).model_dump(mode="json")
    anchor_prefix = hashlib.sha256(json.dumps(
        [instance, value["dataset_id"], value["query"], value.get("run_id")],
        sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16] + "-"
    status = value["status"]
    evidence = value["evidence"]
    query_filters = value["query"].get("filters") or {}
    evidence_only = query_filters.get("answer_mode") in {"evidence", "evidence_only"}
    if evidence_only:
        value["paths"] = focus_lookup_paths(
            value["paths"], value["query"], focus_ids=value.get("focus_seed_ids") or ()
        )
    evidence_index = {item["evidence_id"]: index for index, item in enumerate(evidence, 1)}
    evidence_by_id = {item["evidence_id"]: item for item in evidence}
    relation_levels = relation_evidence_levels(value.get("paths", []))
    anchors_shown = set()
    citation_ids = list(value.get("lookup_evidence_ids", []))
    st.divider()
    with st.container(border=True):
        st.caption("你的问题")
        st.write(value["query"].get("question") or "查询结果")
        query_exp = value.get("query_expansion") or {}
        expanded_terms = query_exp.get("terms") or []
        code_symbols = query_exp.get("code_symbols") or []
        intent_labels = {
            "membership": "正式版包含核查",
            "change": "改动与合并核查",
            "decision": "设计决策追溯",
            "release": "版本发布查询",
            "code": "源码符号定位",
        }
        intent_text = intent_labels.get(query_exp.get("intent"))
        understand_parts = []
        if intent_text:
            understand_parts.append(f"意图：{intent_text}")
        if expanded_terms:
            understand_parts.append("补充英文词：" + "、".join(expanded_terms))
        if code_symbols:
            understand_parts.append("代码符号：" + "、".join(code_symbols))
        if understand_parts:
            st.caption("检索理解（不改原问题）：" + " · ".join(understand_parts))
        if value.get("paths") or value.get("timeline"):
            st.markdown(f"[跳到可视化](#{anchor_prefix}visual)")
    show_telemetry(value, evidence_only=evidence_only, instance=instance)
    timings = value.get("timings_ms") or {}
    details = []
    if value.get("query_mode"):
        details.append("Cypher 按需子图" if value["query_mode"] != "snapshot" else "全图快照")
    if timings.get("retrieve_graph") is not None:
        details.append(f"图谱检索 {timings['retrieve_graph']:.0f} ms")
    if timings.get("expand_ms") is not None:
        details.append(f"前置理解 {timings['expand_ms']:.0f} ms")
    if timings.get("answer_ms") is not None:
        details.append(f"模型问答 {timings['answer_ms']:.0f} ms")
    if details:
        st.caption(" · ".join(details))
    if value.get("investigation_trace"):
        show_investigation_trace(value)
    answer, visual = st.columns([5, 4], gap="medium")
    with answer:
        st.subheader("原文查证" if evidence_only else "回答")
        if evidence_only:
            st.caption("实时检索本机冻结数据。请沿关系链查看原文，再判断它支持什么结论。")
        external = any(
            isinstance(gap, dict) and gap.get("reason") == "external_project"
            for gap in value.get("gaps", [])
        ) and status == "unsupported"
        status_text = {
            "ok": "已找到可核对的记录" if evidence_only else "查询已返回",
            "empty": "本次数据范围未返回可支持答案的记录",
            "unsupported": (
                "超出冻结仓库范围，已停止查证"
                if external else "当前资料或功能暂不支持这次请求"
            ),
            "error": "查询服务失败",
        }[status]
        {"ok": st.success, "empty": st.info, "unsupported": st.warning, "error": st.error}[
            status
        ](status_text)
        if external:
            st.warning(
                "当前冻结数据只覆盖 pallets/itsdangerous。其他仓库无法核验，"
                "为避免编造，本次不输出猜测性结论。"
            )
        if value["error"]:
            if value["error"].get("code") == "provider_balance_exhausted":
                st.warning("DeepSeek 余额不足。本次查询已暂停。")
            elif value["error"].get("code") in {"provider_auth_failed", "missing_deepseek_api_key"}:
                st.warning("DeepSeek 凭据不可用。更新本机配置后可重试。")
            else:
                st.caption("请稍后重试，或检查检索、图数据库和模型配置。")
            if not evidence_only and value["error"].get("run_id"):
                st.info("可以切换到「只查证据」后再次提交本题。")
        for n, claim in enumerate(value["claims"], 1):
            with st.container(border=True):
                st.caption(f"结论 {n:02d}")
                st.write(claim["text"])
                ids = claim.get("evidence_ids", [])
                citation_ids.extend(ids)
                show_claim_evidence(
                    ids, evidence_index, evidence_by_id, relation_levels, anchor_prefix,
                    anchors_shown,
                )
        if evidence_only and not value["claims"]:
            lookup_ids = value.get("lookup_evidence_ids") or [
                item["evidence_id"] for item in evidence[:8]
            ]
            citation_ids.extend(lookup_ids)
            with st.container(border=True):
                st.caption("检索命中原文")
                show_claim_evidence(
                    lookup_ids, evidence_index, evidence_by_id, relation_levels,
                    anchor_prefix, anchors_shown,
                )
    with visual, st.container(border=True):
        if value.get("paths") or value.get("timeline"):
            st.markdown(f'<a id="{anchor_prefix}visual"></a>', unsafe_allow_html=True)
        if value.get("timeline"):
            citation_ids.extend(show_timeline(value, evidence_index, anchor_prefix))
            if value["paths"]:
                with st.expander("查看关联路径"):
                    citation_ids.extend(
                        show_relation_card(
                            value, evidence_index, anchor_prefix, relation_levels
                        )
                    )
        else:
            citation_ids.extend(
                show_relation_card(value, evidence_index, anchor_prefix, relation_levels)
            )
        citation_ids.extend(
            show_git_checks(
                value.get("git_checks") or [], evidence_by_id, evidence_index,
                relation_levels,
            )
        )
    shown = set(citation_ids)
    supplemental = [
        item for item in evidence if item["evidence_id"] not in shown
    ]
    show_evidence(
        supplemental, title="补充原文证据", anchor_prefix=anchor_prefix,
        relation_levels=relation_levels, anchors_shown=anchors_shown,
    )
    show_gaps(value["gaps"], instance=anchor_prefix, full_history=full_history)
    with st.expander("本次查询详情", key=f"{anchor_prefix}details", on_change="rerun") as panel:
        if panel.open:
            st.download_button(
                "下载完整查询记录", json.dumps(value, ensure_ascii=False), mime="application/json",
                file_name="historykg-query.json", key=f"{anchor_prefix}query-download",
                on_click="ignore",
            )
            st.json({**value, "gaps": value["gaps"][:50]}, expanded=False)


def show_job(job):
    job = BuildJob_v1.model_validate(job).model_dump(mode="json")
    status, stage = job["status"], job["stage"]
    st.subheader(f"{job['repo']} · {STATUS_NAMES[status]}")
    st.write(f"当前阶段：{STAGE_NAMES[stage]}")
    completed = job.get("completed_stages", [])
    if completed:
        st.write("已完成：" + " → ".join(STAGE_NAMES[s] for s in completed))
    if status in {"ready", "partial"}:
        st.success("已有可查询数据。回答受下列已采范围限制。")
    elif status in {"failed", "blocked"}:
        st.error("尚未发布可查询数据。" if status == "failed"
                 else "当前任务暂停，尚未发布可查询数据。")
    elif status == "unsupported":
        st.warning("当前仅支持可读取的公开 GitHub Python 仓库。")
    else:
        st.info("任务仍在运行；页面只读取进度，刷新不会重新启动构建。")
    if job["coverage"]:
        st.markdown("**实际覆盖**")
        coverage = job["coverage"]
        labels = {"sources": "冻结来源", "complete_units": "完整讨论", "file_snapshots": "文件快照"}
        for column, (key, label) in zip(st.columns(3), labels.items(), strict=True):
            column.metric(label, coverage.get(key, "未汇总"))
        st.caption("覆盖本次自动限定的资料范围；同一文件的不同提交分别计为快照。")
        time_range = coverage.get("time_range", {})
        if time_range:
            st.caption(f"已采记录时间：{time_range.get('earliest') or '未知'} 至 "
                       f"{time_range.get('latest') or '未知'}")
        with st.expander("覆盖清单与采集上限"):
            st.json(coverage, expanded=False)
    if job["counts"]:
        with st.expander("阶段产出记录"):
            st.json(job["counts"], expanded=True)
    show_gaps(job["gaps"], instance=f"{job['job_id']}-",
              full_history=job["profile_version"] == "full_history_v1")
    if job["error"]:
        error = job["error"]
        st.error(error.get("message") or error.get("code") or "后端返回了构建错误。")
    with st.expander("任务详情（诊断）"):
        # Local paths and backend connection configuration are not sent to the UI.
        st.json({k: job[k] for k in ("job_id", "dataset_id", "profile_version", "status",
                 "stage", "created_at", "updated_at", "usage", "resume_from")}, expanded=False)
    return status in {"ready", "partial"} and bool(job["dataset_id"])


def question_form(job):
    quick_examples = [
        ("为什么去掉 simplejson？", "决策原因"),
        ("PR #372 改了哪些文件？哪个正式版包含？", "改动追溯"),
        ("2.0.1 是哪天出的？", "版本发布"),
        ("为什么移除了 OAuth token 认证？", "假前提拒答"),
    ]
    answer_mode = st.radio(
        "查询模式",
        ["kg_agent", "fast", "evidence_only"],
        format_func={
            "kg_agent": "智能图谱查证（默认推荐）",
            "fast": "快速单轮回答",
            "evidence_only": "只查证据（可离线）",
        }.__getitem__,
        horizontal=True,
        key=f"{job['dataset_id']}-answer-mode",
        help=(
            "默认模式：沿 Neo4j 显式图谱导航并适度思考，按需精读完整原文与冻结 Git 补丁；"
            "快速模式保留单轮极速对照；只查证据严格零模型调用。"
        ),
    )
    with st.form("question_form"):
        question = st.text_input("想了解这个项目的哪段历史？", placeholder="用自然语言提问")
        submitted = st.form_submit_button("查询")
    with st.expander("查看已有时间线、依赖或版本关系"):
        kind = st.selectbox(
            "查询方式",
            ["search", "trace", "timeline", "dependencies", "compare"],
            format_func=lambda k: {
                "search": "问答",
                "trace": "关系追溯",
                "timeline": "时间线",
                "dependencies": "文件依赖",
                "compare": "已采版本比较",
            }[k],
            key=f"{job['dataset_id']}-query-kind",
        )
    chosen_question = None
    if submitted and question.strip():
        chosen_question = question.strip()
    elif job.get("repo") == "pallets/itsdangerous":
        st.caption("快速演示示例（点击直接提问）：")
        cols = st.columns(len(quick_examples))
        for idx, (col, (ex_q, tag)) in enumerate(zip(cols, quick_examples, strict=True)):
            if col.button(tag, key=f"demo-ex-{idx}", help=ex_q):
                chosen_question = ex_q
    if chosen_question:
        spinner = (
            "沿 Neo4j 图谱逐步查证，并逐字核对冻结原文…"
            if answer_mode == "kg_agent"
            else "检索本机冻结证据并核对原文…"
        )
        with st.spinner(spinner):
            try:
                result = backend.ask(
                    job["dataset_id"], chosen_question, kind, answer_mode=answer_mode
                )
                st.session_state["answer"] = (job["dataset_id"], result)
            except Exception:
                st.error("查询调用失败，请由安装者检查服务连接。")
                st.session_state.pop("answer", None)
    saved = st.session_state.get("answer")
    if saved and saved[0] == job["dataset_id"]:
        show_result(saved[1], full_history=job["profile_version"] == "full_history_v1")


def show_frozen_dataset(directory):
    try:
        manifest = json.loads((Path(directory) / "manifest.json").read_text(encoding="utf-8"))
        dataset = {key: manifest[key] for key in ("dataset_id", "profile_version", "repo")}
        repo = manifest["repo"]
        source_count = len(manifest["sources"])
    except (OSError, ValueError, KeyError, TypeError):
        st.error("无法读取冻结数据的清单。请检查演示数据的位置。")
        return
    st.subheader(repo)
    frozen_at = manifest.get("retrieved_at")
    scope = f"冻结于 {frozen_at[:10]} · {source_count:,} 条来源" if frozen_at else (
        f"{source_count:,} 条冻结来源"
    )
    st.caption(scope)
    question_form(dataset)


@st.fragment(run_every="3s")
def current_job():
    job_id = st.session_state.get("job_id")
    if not job_id:
        return
    try:
        job = backend.get(job_id)
    except Exception:
        st.error("无法读取当前构建任务。请由安装者检查任务目录与服务配置。")
        return
    ready = show_job(job)
    if job["status"] in {"blocked", "failed"}:
        if st.button("继续构建", help="从后端已保存的阶段继续，不重新采集已完成资料。"):
            try:
                backend.resume(job_id)
                st.rerun(scope="fragment")
            except Exception:
                st.error("恢复失败，请由安装者检查后端配置。")
    if ready:
        question_form(job)


def main():
    st.set_page_config(page_title="项目历史知识图谱", page_icon="🔎", layout="wide")
    st.markdown(
        """<style>
        [data-testid="stMetricValue"] p {
            font-size: 1.45rem !important;
            line-height: 1.25 !important;
            white-space: nowrap !important;
        }
        [data-testid="stMetricValue"] .stMarkdownEllipsis {
            overflow: visible !important;
        }
        [data-testid="stMetricLabel"] p {
            font-size: 0.82rem !important;
        }
        </style>""",
        unsafe_allow_html=True,
    )
    st.caption("HISTORYKG  /  开源项目考古")
    st.title("项目历史知识图谱")
    st.write("提问，查看答案、关系和 GitHub 原文。")
    replay_path = os.environ.get("HISTORYKG_REPLAY_FILE")
    if replay_path:
        try:
            replay = json.loads(Path(replay_path).read_text(encoding="utf-8"))
            mode = ("冻结真实结果重放" if replay.get("mode") == "real_public_query"
                    else "开发示例重放")
            st.warning(f"{mode} · 原响应保存时间：{replay['recorded_at']}")
            st.caption("本页展示保存的原始响应；当前不启动构建或模型查询。")
            job = BuildJob_v1.model_validate(replay["job"]).model_dump(mode="json")
            if show_job(job):
                for index, response in enumerate(replay["queries"]):
                    if response["dataset_id"] != job["dataset_id"]:
                        raise ValueError("重放数据版本不一致")
                    show_result(response, instance=f"replay-{index}",
                                full_history=job["profile_version"] == "full_history_v1")
            with st.expander("冻结响应来源记录"):
                st.json(replay.get("provenance", {}), expanded=False)
        except (KeyError, ValueError, OSError, ValidationError):
            st.error("冻结结果文件无法核验，请由安装者检查备份。")
        return
    frozen_directory = os.environ.get("HISTORYKG_DEMO_DATASET_DIR")
    if frozen_directory:
        show_frozen_dataset(frozen_directory)
        return
    existing = st.query_params.get("job")
    if not existing and "job_id" not in st.session_state:
        existing = os.environ.get("HISTORYKG_DEMO_JOB_ID")
    if existing and existing != st.session_state.get("job_id"):
        st.session_state["job_id"] = existing
        st.session_state.pop("answer", None)
    with st.form("repository_form"):
        url = st.text_input("仓库链接", placeholder="https://github.com/owner/repository")
        submitted = st.form_submit_button("开始整理")
    if submitted:
        try:
            job = backend.start(url.strip())
            st.session_state["job_id"] = job["job_id"]
            st.query_params["job"] = job["job_id"]
            st.session_state.pop("answer", None)
        except (ValueError, ValidationError):
            st.warning("暂不支持此输入，请填写公开 GitHub Python 仓库链接。")
        except Exception:
            st.error("构建服务暂不可用，请由安装者检查配置。")
    current_job()


if __name__ == "__main__":
    main()
