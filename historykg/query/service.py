"""QueryResult assembly around actual graph paths and P4's single answerer."""

from __future__ import annotations

import re
import time
import uuid
from pathlib import Path

from pydantic import ValidationError

from historykg.contracts import QueryRequest_v1, QueryResult_v1
from historykg.graph.store import GraphStore, read_package, settings
from historykg.ingest.github import FULL_HISTORY, discussion_mapping
from historykg.io import read_json, write_json

from .frozen_git import patches_by_thread
from .frozen_index import (
    fetch_frozen_sources,
    fetch_git_diff_sources,
    frozen_source_ids,
    has_frozen_sources,
    verify_index,
)
from .history_evidence import (
    CLOSURE,
    LINE_DIFF,
    SNAPSHOT,
    decision_passages,
    decision_paths,
    historical_passages,
    inferred_search_intent,
    is_release_membership_question,
    official_closure_passages,
    search_intent,
    targeted_paths,
)
from .retrieval import (
    METHOD_VERSION,
    NUMBER_PATTERN,
    PATH_PATTERN,
    context_candidates,
    context_evidence,
    enrich_evidence,
    external_github_references,
    focused_history_context,
    github_object_references,
    graph_sources,
    history_scope_seeds,
    offline_aliases,
    rank_history_threads,
    resolve_seeds,
    retrieve,
    seed_from_sources,
)

REPOSITORY_TIMELINE_PATTERN = re.compile(
    r"(?:全仓|全仓库|全项目|整个仓库|整个项目|全部仓库|全部项目|"
    r"repository[\s-]+(?:wide|timeline)|"
    r"(?:whole|entire|full)\s+(?:the\s+)?(?:repository|repo)"
    r"(?:\s+(?:history|timeline))?|"
    r"all\s+(?:the\s+)?(?:repository|repo)"
    r"(?:\s+(?:history|events|timeline))?|"
    r"(?:本仓库|这个仓库).{0,8}(?:完整|全部|所有).{0,4}(?:时间线|事件|历史))",
    re.IGNORECASE,
)


def _request(request) -> QueryRequest_v1:
    value = request.model_dump() if hasattr(request, "model_dump") else request
    parsed = QueryRequest_v1.model_validate(value)
    if not parsed.dataset_id.strip() or not parsed.question.strip():
        raise ValueError("请提供dataset_id和非空自然语言问题")
    return parsed


def _repository_wide_timeline_requested(question: str) -> bool:
    return bool(REPOSITORY_TIMELINE_PATTERN.search(question))


def _blocked_external_retrieval(references: list[dict]) -> dict:
    urls = [reference["url"] for reference in references]
    return {
        "source_ids": [],
        "scores": {},
        "origins": {},
        "raw_discussion": {
            "status": "skipped",
            "hits": [],
            "reason": "external_project",
            "references": urls,
        },
        "mapped_hits": [],
        "backend": {
            "discussion": "skipped_external_project",
            "adapter": "external_scope_block",
            "visible_source_ids": [],
        },
    }


def _timeline_relations(package: dict, subject_ids: set[str], paths: list[dict],
                        *, full_repository: bool) -> list[dict]:
    events = sorted((relation for relation in package["relations"]
                     if relation.get("occurred_at")),
                    key=lambda relation: (relation["occurred_at"], relation["id"]))
    if full_repository:
        return events
    path_relation_ids = {
        relation_id
        for path in paths
        for relation_id in path["relation_ids"]
    }
    return [
        relation for relation in events
        if relation["id"] in path_relation_ids
        or relation["from_id"] in subject_ids
        or relation["to_id"] in subject_ids
    ]


def _hydrate_cypher_package(store, dataset_id: str, meta: dict, scoped_url: str | None, *,
                            question: str, intent: str | None, scope_kind: str,
                            req: QueryRequest_v1, needs_release: bool = False) -> dict:
    """Build a minimal in-memory view using only indexed Neo4j/SQLite lookups
    (never full snapshot)."""
    repo = meta["manifest"]["repo"]
    pkg = {
        "manifest": meta["manifest"],
        "subjects": meta["subjects"],
        "dataset_dir": meta["dataset_dir"],
        "fingerprint": meta["fingerprint"],
        "retrieval_index": meta.get("retrieval_index"),
        "entities": [],
        "relations": [],
        "evidence": [],
        "sources": None,
        "visible_source_ids": [],
    }
    entity_map = {}
    local_numbers = {int(a or b) for a, b in NUMBER_PATTERN.findall(question)}
    for ref in github_object_references(question):
        if ref["repo"] == repo.casefold():
            local_numbers.add(ref["number"])
    if local_numbers:
        for ent in store.fetch_entities(
            dataset_id, types=["Issue", "PullRequest"], numbers=sorted(local_numbers)
        ):
            entity_map[ent["id"]] = ent
    if scope_kind == "timeline" or intent in {"release", "membership"} or needs_release:
        for ent in store.fetch_entities(dataset_id, types=["Release"]):
            entity_map[ent["id"]] = ent
        for ent in store.fetch_entities(dataset_id, types=["Project"]):
            entity_map[ent["id"]] = ent
    file_paths = sorted({p for p in PATH_PATTERN.findall(question)})
    if file_paths:
        for ent in store.fetch_entities(dataset_id, types=["File"], paths=file_paths):
            entity_map[ent["id"]] = ent
    elif scope_kind in {"dependencies", "compare"}:
        for ent in store.fetch_entities(dataset_id, types=["File"]):
            entity_map[ent["id"]] = ent
    ext_tokens = sorted(
        {t for t in re.findall(r"[a-z_][a-z_0-9.]*", question.lower()) if len(t) >= 2}
    )
    if ext_tokens and hasattr(store, "fetch_extended_subjects"):
        for ent in store.fetch_extended_subjects(dataset_id, ext_tokens):
            entity_map[ent["id"]] = ent
    if req.seed_ids:
        for ent in store.fetch_entities(dataset_id, ids=req.seed_ids):
            entity_map[ent["id"]] = ent
    pkg["entities"] = list(entity_map.values())
    if scoped_url is not None:
        all_sids = frozen_source_ids(scoped_url)
        pkg["visible_source_ids"] = all_sids
        if len(all_sids) <= 500:
            pkg["sources"] = fetch_frozen_sources(scoped_url)
    return pkg


def _sources_for_passages(scoped_url: str, repo: str, intent: str | None,
                          numbers: set[str], commit_shas: set[str],
                          extra_ids: set[str], *, needs_release: bool = False) -> list[dict]:
    collected = {}
    if extra_ids:
        for s in fetch_frozen_sources(scoped_url, ids=sorted(extra_ids)):
            collected[s["source_id"]] = s
    if intent in {"release", "membership"} or needs_release:
        for s in fetch_frozen_sources(
            scoped_url,
            url_prefixes=[f"https://api.github.com/repos/{repo}/releases"],
        ):
            collected[s["source_id"]] = s
    if intent == "membership" or needs_release:
        for s in fetch_frozen_sources(scoped_url, kinds=["git_output"]):
            collected[s["source_id"]] = s
    if intent == "code":
        for s in fetch_frozen_sources(
            scoped_url,
            url_prefixes=[f"https://api.github.com/repos/{repo}/git/ref/heads/"],
        ):
            collected[s["source_id"]] = s
        for s in fetch_frozen_sources(scoped_url, kinds=["code"]):
            collected[s["source_id"]] = s
    if intent in {"membership", "change", "decision"}:
        pr_nums = set(numbers)
        prefixes = [
            f"https://api.github.com/repos/{repo}/pulls/{n}" for n in sorted(pr_nums)
        ] + [
            f"https://api.github.com/repos/{repo}/issues/{n}" for n in sorted(pr_nums)
        ] + [
            f"https://github.com/{repo}/pull/{n}" for n in sorted(pr_nums)
        ] + [
            f"https://github.com/{repo}/issues/{n}" for n in sorted(pr_nums)
        ]
        if prefixes:
            for s in fetch_frozen_sources(scoped_url, url_prefixes=prefixes):
                collected[s["source_id"]] = s
        if intent in {"change", "decision"} and commit_shas:
            for s in fetch_git_diff_sources(scoped_url, sorted(commit_shas)):
                collected[s["source_id"]] = s
    return list(collected.values())


def _inferred_thread_numbers(retrieved: dict, package: dict, *, limit: int) -> list[int]:
    """Extract top unique Issue/PR thread numbers from ranked retrieval results."""
    sources = dict(retrieved.get("matched_sources") or {})
    if package.get("sources"):
        for s in package["sources"]:
            sources.setdefault(s["source_id"], s)
    numbers: list[int] = []
    seen: set[int] = set()
    for sid in retrieved.get("source_ids", []):
        source = sources.get(sid)
        if not source:
            continue
        mapped = discussion_mapping(source)
        if mapped and mapped.get("number") is not None:
            num = int(mapped["number"])
            if num not in seen:
                seen.add(num)
                numbers.append(num)
                if len(numbers) >= limit:
                    return numbers
    for hit in retrieved.get("mapped_hits", []):
        raw_num = (hit.get("hit") or {}).get("number")
        if raw_num is not None:
            num = int(raw_num)
            if num not in seen:
                seen.add(num)
                numbers.append(num)
                if len(numbers) >= limit:
                    return numbers
    return numbers


def _resolve_intents(
    question: str,
    *,
    full: bool,
    kind: str,
    query_hints: dict | None,
) -> tuple[str | None, str | None, str | None, dict]:
    """Combine deterministic regex routes with structured pre-retrieval LLM fallback hints."""
    hints = query_hints if isinstance(query_hints, dict) else {}
    hint_intent = hints.get("intent")
    if hint_intent not in {"change", "membership", "decision", "release", "code"}:
        hint_intent = None
    code_symbols = [
        str(s).strip()
        for s in (hints.get("code_symbols") or ())
        if isinstance(s, str) and str(s).strip()
    ]
    needs_diff = bool(hints.get("needs_diff"))
    needs_release = bool(hints.get("needs_release"))
    needs_official_status = bool(hints.get("needs_official_status"))

    intent = search_intent(question) if full and kind == "search" else None
    inferred_intent = (
        inferred_search_intent(question)
        if full and kind == "search" and intent is None
        else None
    )
    if full and kind == "search" and intent is None:
        if inferred_intent is None:
            if hint_intent is not None:
                inferred_intent = hint_intent
            elif needs_release:
                inferred_intent = "membership"
            elif needs_official_status or needs_diff:
                inferred_intent = "change"
            elif code_symbols:
                inferred_intent = "code"
        elif inferred_intent == "change" and (hint_intent == "membership" or needs_release):
            inferred_intent = "membership"
        elif inferred_intent == "membership" and hint_intent == "release" and not (
            NUMBER_PATTERN.search(question) or github_object_references(question)
        ):
            inferred_intent = "release"
        elif inferred_intent == "change" and hint_intent == "decision" and not (
            NUMBER_PATTERN.search(question) or github_object_references(question)
        ):
            inferred_intent = "decision"
    effective_intent = intent or inferred_intent
    parsed_hints = {
        "intent": hint_intent,
        "code_symbols": code_symbols,
        "needs_diff": needs_diff,
        "needs_release": needs_release,
        "needs_official_status": needs_official_status,
    }
    return intent, inferred_intent, effective_intent, parsed_hints


def _dedupe_paths(paths: list[dict]) -> list[dict]:
    distinct = {}
    for path in paths:
        key = tuple(sorted(path["relation_ids"]))
        distinct.setdefault(key, path)
    return list(distinct.values())


def prepare_query(
    request,
    *,
    config: dict | None = None,
    extra_terms: list[str] | tuple[str, ...] | None = None,
    query_hints: dict | None = None,
) -> dict:
    """Return exact candidates and paths via Cypher subgraph traversal (or snapshot fallback)."""
    started = time.perf_counter()
    req, cfg = _request(request), settings(config)
    system = cfg.get("system", "B")
    if system not in {"A", "B"}:
        raise ValueError("system只支持A或B")
    with GraphStore(cfg) as store:
        use_cypher = (
            cfg.get("query_mode", "cypher_subgraph") != "snapshot"
            and hasattr(store, "dataset_meta")
        )
        meta = store.dataset_meta(req.dataset_id) if use_cypher else None
        if meta is None:
            use_cypher = False
        if use_cypher:
            package_meta = meta
            full = package_meta["manifest"].get("profile_version") == FULL_HISTORY
            if cfg.get("dataset_dir"):
                current = read_package(cfg["dataset_dir"])
                if current["fingerprint"] != package_meta["fingerprint"]:
                    raise ValueError("输入目录与已冻结图库版本不一致")
            intent, inferred_intent, effective_intent, parsed_hints = _resolve_intents(
                req.question, full=full, kind=req.kind, query_hints=query_hints
            )
            decision_needs_release = bool(
                effective_intent == "decision"
                and (parsed_hints["needs_release"] or is_release_membership_question(req.question))
            )
            question = SNAPSHOT.sub("", req.question) if effective_intent else req.question
            scope_kind = "timeline" if effective_intent == "release" else req.kind
            external_references = external_github_references(
                req.question, package_meta["manifest"]["repo"]
            )
            scoped_url = None
            if not external_references:
                if not package_meta.get("retrieval_index"):
                    raise ValueError("数据集缺少冻结讨论索引，请从冻结包重新导入（load）。")
                scoped_url = verify_index(
                    cfg.get("database_url"), package_meta["retrieval_index"], req.dataset_id
                )
                if not has_frozen_sources(scoped_url):
                    use_cypher = False
        if not use_cypher:
            package = store.snapshot(req.dataset_id)
            if package is None:
                raise ValueError("数据集尚未就绪或不存在")
            full = package["manifest"].get("profile_version") == FULL_HISTORY
            if cfg.get("dataset_dir"):
                current = read_package(cfg["dataset_dir"])
                if current["fingerprint"] != package["fingerprint"]:
                    raise ValueError("输入目录与已冻结图库版本不一致")
            intent, inferred_intent, effective_intent, parsed_hints = _resolve_intents(
                req.question, full=full, kind=req.kind, query_hints=query_hints
            )
            decision_needs_release = bool(
                effective_intent == "decision"
                and (parsed_hints["needs_release"] or is_release_membership_question(req.question))
            )
            question = SNAPSHOT.sub("", req.question) if effective_intent else req.question
            scope_kind = "timeline" if effective_intent == "release" else req.kind
            external_references = external_github_references(
                req.question, package["manifest"]["repo"]
            )
            scoped_url = None
        else:
            package = _hydrate_cypher_package(
                store, req.dataset_id, package_meta, scoped_url,
                question=question, intent=effective_intent, scope_kind=scope_kind, req=req,
                needs_release=decision_needs_release,
            )

        scope_seeds = history_scope_seeds(question, scope_kind, package) if (
            full and not req.seed_ids
        ) else []
        seeds, gaps = (
            (scope_seeds, []) if scope_seeds else resolve_seeds(question, package, req.seed_ids)
        )
        resolved_seeds = seeds[:]
        has_explicit_target = bool(
            req.seed_ids
            or NUMBER_PATTERN.search(question)
            or github_object_references(question)
        )
        inferred_numbers: list[int] = []
        inferred_seeds: list[str] = []
        retrieval_notices = []
        timeline_scope = None
        timeline_subject_ids = []
        if external_references:
            gaps = [
                gap for gap in gaps
                if not (isinstance(gap, dict) and gap.get("reason") == "external_project")
            ]
            gaps.append({
                "reason": "external_project",
                "message": "问题明确引用仓库外对象；已阻断本库检索和回答",
                "references": [reference["url"] for reference in external_references],
            })
            retrieved = _blocked_external_retrieval(external_references)
            paths, candidates, timeline = [], [], []
            supported = False
            if use_cypher:
                package["sources"] = package.get("sources") or []
        else:
            if not use_cypher:
                if not package.get("retrieval_index"):
                    raise ValueError("数据集缺少冻结讨论索引，请从冻结包重新导入（load）。")
                scoped_url = verify_index(
                    cfg.get("database_url"), package["retrieval_index"], req.dataset_id
                )
            retrieved = retrieve(
                question, package, database_url=scoped_url,
                scoped_url=scoped_url if use_cypher else None,
                extra_terms=extra_terms,
                **({"prioritize_titles": True} if req.filters.get("answer_mode") in
                   {"evidence", "evidence_only"} else {}),
            )
            retrieved["backend"]["frozen_index"] = package["retrieval_index"]
            compound_decision = effective_intent == "decision" and (
                decision_needs_release
                or parsed_hints["needs_diff"]
                or LINE_DIFF.search(question)
            )
            infer_candidates = inferred_intent in {"change", "membership"} or compound_decision
            if infer_candidates and not has_explicit_target:
                inferred_limit = 4
                title_sources = fetch_frozen_sources(scoped_url, kinds=["issue_body", "pr_body"])
                raw_terms = (query_hints or {}).get("raw_keywords") or ()
                patches = None
                if parsed_hints["needs_diff"] or LINE_DIFF.search(question):
                    patches = patches_by_thread(
                        package["dataset_dir"], dataset_id=req.dataset_id,
                        repo=package["manifest"]["repo"],
                    )
                title_rank = rank_history_threads(
                    question, title_sources, extra_terms or (),
                    [term for term in raw_terms if isinstance(term, str)], patches=patches,
                )
                text_rank = _inferred_thread_numbers(retrieved, package, limit=inferred_limit)
                ranked_numbers = dict.fromkeys([*title_rank[:3], *text_rank])
                inferred_numbers = list(ranked_numbers)[:inferred_limit]
                if inferred_numbers:
                    if use_cypher:
                        cand_ents = store.fetch_entities(
                            req.dataset_id,
                            types=["Issue", "PullRequest"],
                            numbers=inferred_numbers,
                        )
                    else:
                        wanted_nums = set(inferred_numbers)
                        cand_ents = [
                            e for e in package["entities"]
                            if e["type"] in {"Issue", "PullRequest"}
                            and int(e["properties"].get("number", e["key"])) in wanted_nums
                        ]
                    num_rank = {n: i for i, n in enumerate(inferred_numbers)}
                    cand_ents.sort(
                        key=lambda e: (
                            num_rank.get(int(e["properties"].get("number", e["key"])), 999),
                            0 if e["type"] == "PullRequest" else 1,
                            e["id"],
                        )
                    )
                    inferred_seeds = [e["id"] for e in cand_ents]
                    if use_cypher and cand_ents:
                        package["entities"] = list(
                            {e["id"]: e for e in [*package["entities"], *cand_ents]}.values()
                        )
            if cfg.get("graph_expand_seeds", True) and effective_intent not in {"release", "code"}:
                if use_cypher and hasattr(store, "seed_entities_by_sources"):
                    source_seeds = store.seed_entities_by_sources(
                        req.dataset_id, retrieved["source_ids"]
                    )
                    if not source_seeds:
                        source_seeds = seed_from_sources(package, retrieved["source_ids"])
                else:
                    source_seeds = seed_from_sources(package, retrieved["source_ids"])
            else:
                source_seeds = []
            seeds = list(dict.fromkeys(inferred_seeds + seeds + source_seeds))[:8]
            timeline_subject_ids = (
                resolved_seeds if req.kind == "timeline" and resolved_seeds else seeds
            )
            default_kinds = (
                package_meta.get("relation_types")
                if use_cypher
                else sorted({r["type"] for r in package["relations"]})
            )
            kinds = {"dependencies": ["Imports"], "compare": ["ChangesTo"]}.get(
                req.kind, default_kinds
            )
            if full and req.kind == "timeline" and not use_cypher:
                kinds = sorted({r["type"] for r in package["relations"] if r.get("occurred_at")})
            path_limit = int(cfg.get("graph_path_limit", 50))
            graph_depth = int(cfg.get("graph_depth", 3))
            if req.kind == "timeline" and scope_seeds:
                graph_depth = 1
            if use_cypher and req.kind == "timeline" and full:
                tl_rels = store.fetch_relations(req.dataset_id, has_occurred_at=True)
                kinds = sorted({r["type"] for r in tl_rels})
            paths = (
                store.paths(
                    req.dataset_id,
                    timeline_subject_ids if req.kind == "timeline" else seeds,
                    depth=graph_depth,
                    limit=path_limit,
                    kinds=kinds,
                )
                if system == "B"
                else []
            )
            if full and system == "B" and req.kind == "trace" and resolved_seeds:
                if use_cypher:
                    seed_ents = store.fetch_entities(req.dataset_id, ids=resolved_seeds)
                else:
                    seed_ents = package["entities"]
                pr_ids = {e["id"] for e in seed_ents if e["type"] == "PullRequest"}
                chosen_prs = sorted(pr_ids.intersection(resolved_seeds))
                if chosen_prs:
                    direct = store.paths(
                        req.dataset_id, chosen_prs, depth=min(2, graph_depth),
                        limit=min(15, path_limit),
                        kinds=["MergedAs", "Touches", "Closes", "ClaimsToClose"],
                    )
                    distinct = {}
                    for path in [*direct, *paths]:
                        key = tuple(sorted(path["relation_ids"]))
                        distinct.setdefault(key, path)
                    paths = list(distinct.values())[:path_limit]
            targeted = []
            if effective_intent == "decision" and system == "B":
                if use_cypher:
                    decs = store.fetch_entities(req.dataset_id, types=["Decision"])
                    subj_ids = sorted({
                        d["properties"]["subject_id"]
                        for d in decs if d["properties"].get("subject_id")
                    })
                    subjs = store.fetch_entities(req.dataset_id, ids=subj_ids)
                    light_rels = [
                        *store.fetch_relations(
                            req.dataset_id, types=["ClaimsToClose", "Closes", "MergedAs"],
                            from_ids=subj_ids,
                        ),
                        *store.fetch_relations(
                            req.dataset_id, types=["ClaimsToClose", "Closes", "MergedAs"],
                            to_ids=subj_ids,
                        ),
                    ]
                    dec_ids = [d["id"] for d in decs]
                    about_rels = store.fetch_relations(
                        req.dataset_id, types=["ABOUT", "EVIDENCED_BY"], from_ids=dec_ids
                    )
                    ev_ids = sorted({
                        eid
                        for d in decs
                        for eid in d["properties"].get("statement_evidence_ids", [])
                    })
                    dec_ev = store.fetch_evidence(req.dataset_id, ev_ids)
                    dec_pkg = {
                        "manifest": package["manifest"],
                        "entities": [*decs, *subjs],
                        "relations": list(
                            {r["id"]: r for r in [*light_rels, *about_rels]}.values()
                        ),
                        "evidence": dec_ev,
                        "sources": fetch_frozen_sources(
                            scoped_url,
                            ids=sorted({e["source_id"] for e in dec_ev}),
                        ),
                    }
                    targeted = decision_paths(
                        dec_pkg, question, include_change_paths=False, extra_terms=extra_terms
                    )
                    chosen_subjs = sorted({
                        edge["to_id"]
                        for edge in about_rels
                        if edge["type"] == "ABOUT"
                        and edge["from_id"] in {p["entity_ids"][0] for p in targeted}
                    })
                    if chosen_subjs:
                        extra_paths = store.targeted_cypher_paths(
                            req.dataset_id, chosen_subjs, "change", 3, 50
                        )
                        if decision_needs_release:
                            extra_paths = [
                                *extra_paths,
                                *store.targeted_cypher_paths(
                                    req.dataset_id, chosen_subjs, "membership", 3, 50
                                ),
                            ]
                        targeted = _dedupe_paths([*targeted, *extra_paths])
                else:
                    targeted = decision_paths(package, question, extra_terms=extra_terms)
                    if decision_needs_release and targeted:
                        dec_ids_hit = {
                            p["entity_ids"][0]
                            for p in targeted
                            if p["entity_ids"][0].startswith("Decision:")
                        }
                        chosen_subjs = sorted({
                            r["to_id"]
                            for r in package["relations"]
                            if r["type"] == "ABOUT" and r["from_id"] in dec_ids_hit
                        })
                        if chosen_subjs:
                            targeted = _dedupe_paths([
                                *targeted,
                                *targeted_paths(package, chosen_subjs, "membership", 3, 50),
                            ])
                paths = [p for p in paths if not any(
                    n.startswith("Decision:") for n in p["entity_ids"]
                )]
                if not targeted:
                    notice = (
                        "冻结图谱未检索到匹配的 Decision 记录。"
                        "只有原文证明该事件存在时才可回答原因。"
                    )
                    retrieval_notices.append(notice)
                    gaps.append(notice)
                paths = [*targeted, *paths][:path_limit]
            if effective_intent in {"release", "membership", "change"} and system == "B":
                if effective_intent == "release":
                    release_seeds = [s for s in resolved_seeds if s.startswith("Release:")]
                    if not release_seeds:
                        release_seeds = [
                            e["id"]
                            for e in package["entities"]
                            if e["type"] == "Release" and e["properties"].get("origin") == "release"
                        ] or [
                            e["id"]
                            for e in package["entities"]
                            if e["type"] == "Release"
                        ]
                    target_seeds = release_seeds
                else:
                    target_seeds = (
                        resolved_seeds if (intent or has_explicit_target) else inferred_seeds
                    )
                if use_cypher:
                    targeted = store.targeted_cypher_paths(
                        req.dataset_id, target_seeds, effective_intent, graph_depth, path_limit
                    )
                else:
                    targeted = targeted_paths(
                        package, target_seeds, effective_intent, graph_depth, path_limit
                    )
                direct_inferred = []
                if not intent and not has_explicit_target and inferred_seeds:
                    direct_inferred = store.paths(
                        req.dataset_id,
                        inferred_seeds[:2],
                        depth=1,
                        limit=min(12, path_limit),
                        kinds=kinds,
                    )
                paths = _dedupe_paths([*targeted, *direct_inferred, *paths])[:path_limit]

            if use_cypher:
                # Hydrate ONLY the entities, relations, evidence and sources touched by
                # paths or supporting rules.
                if req.kind in {"dependencies", "compare"}:
                    supporting = store.fetch_relations(req.dataset_id, types=kinds)
                    package["relations"] = supporting
                else:
                    supporting = []
            else:
                supporting = (
                    [r for r in package["relations"] if r["type"] in kinds]
                    if req.kind in {"dependencies", "compare"}
                    else []
                )

            supported = True
            if req.kind in {"dependencies", "compare"}:
                if not supporting or not seeds:
                    supported = False
                    gaps.append(
                        "缺少所问范围的同快照Imports或双侧ChangesTo记录，"
                        "未追加采集"
                    )
                elif system == "B" and not paths:
                    supported = False
                    gaps.append(
                        "已采关系未连接问题主体，不能以其他文件的记录代答"
                    )
                if req.kind == "compare":
                    files = {e["id"] for e in package["entities"] if e["type"] == "File"}
                    compared = set(resolved_seeds) & files
                    if len(compared) < 2 or not any(
                        r["from_id"] in compared and r["to_id"] in compared for r in supporting
                    ):
                        supported = False
                        gaps.append(
                            "问题没有唯一确定已采且通过ChangesTo相连的"
                            "两侧文件快照"
                        )
            timeline = []
            if req.kind == "timeline":
                full_repository = _repository_wide_timeline_requested(req.question)
                timeline_scope = "repository" if full_repository else "related"
                if use_cypher:
                    events = sorted(
                        store.fetch_relations(req.dataset_id, has_occurred_at=True),
                        key=lambda r: (r["occurred_at"], r["id"]),
                    )
                    package["relations"] = events
                timeline = _timeline_relations(
                    package, set(timeline_subject_ids), paths,
                    full_repository=full_repository,
                )
                if not timeline:
                    supported = False
                    if (
                        any(r.get("occurred_at") for r in package["relations"])
                        if not use_cypher
                        else bool(store.fetch_relations(req.dataset_id, has_occurred_at=True))
                    ):
                        gaps.append(
                            "问题未确定时间线主体或相关路径；"
                            "如需全仓时间线，请明确要求全仓时间线"
                        )
                    else:
                        gaps.append("当前冻结窗口缺少可定位事件时间")

            if use_cypher:
                path_rids = sorted({rid for p in paths for rid in p["relation_ids"]})
                path_eids = sorted({eid for p in paths for eid in p["entity_ids"]})
                tl_eids = sorted({r[k] for r in timeline for k in ("from_id", "to_id")})
                all_rids = sorted(set(path_rids) | {r["id"] for r in timeline})
                all_ent_ids = sorted(
                    set(path_eids)
                    | set(tl_eids)
                    | set(resolved_seeds)
                    | set(inferred_seeds)
                    | set(seeds)
                )
                rel_rows = store.fetch_relations(req.dataset_id, ids=all_rids)
                ent_rows = store.fetch_entities(req.dataset_id, ids=all_ent_ids)
                ev_ids = sorted({
                    *{eid for r in rel_rows for eid in r.get("evidence_ids", [])},
                    *{eid for e in ent_rows for eid in e.get("evidence_ids", [])},
                    *{
                        eid
                        for e in ent_rows
                        if e["type"] == "Decision"
                        for eid in (
                            e["properties"].get("statement_evidence_ids", [])
                            + e["properties"].get("rationale_evidence_ids", [])
                        )
                    },
                })
                ev_rows = store.fetch_evidence(req.dataset_id, ev_ids)
                needed_sids = {e["source_id"] for e in ev_rows}
                needed_sids.update(retrieved.get("source_ids", []))
                needed_sids.update(
                    eid for eid in path_eids if eid in set(package["visible_source_ids"])
                )
                nums = {
                    n
                    for p in paths
                    for n in p.get("entity_ids", [])
                    if n.startswith(("PullRequest:", "Issue:"))
                }
                pr_numbers = {
                    str(e["properties"].get("number", e["key"]))
                    for e in ent_rows
                    if e["id"] in nums or e["id"] in set(resolved_seeds) | set(inferred_seeds)
                }
                for a, b in NUMBER_PATTERN.findall(question):
                    pr_numbers.add(a or b)
                for n in inferred_numbers:
                    pr_numbers.add(str(n))
                commit_shas = {
                    e["properties"].get("sha", e["key"])
                    for e in ent_rows
                    if e["type"] == "Commit"
                }
                passage_sources = _sources_for_passages(
                    scoped_url,
                    package["manifest"]["repo"],
                    effective_intent,
                    pr_numbers,
                    commit_shas,
                    needed_sids,
                    needs_release=decision_needs_release,
                )
                merged_sources = {s["source_id"]: s for s in (package["sources"] or [])}
                merged_sources.update(retrieved.get("matched_sources", {}))
                for s in passage_sources:
                    merged_sources[s["source_id"]] = s
                package["sources"] = list(merged_sources.values())
                package["entities"] = list(
                    {e["id"]: e for e in [*package["entities"], *ent_rows]}.values()
                )
                package["relations"] = list(
                    {r["id"]: r for r in [*package["relations"], *rel_rows]}.values()
                )
                package["evidence"] = ev_rows

            expansion = graph_sources(package, paths)
            candidates = context_candidates(
                package, retrieved, expansion, question=question, extra_terms=extra_terms
            )
            if effective_intent == "decision":
                focal = (
                    decision_passages(
                        package,
                        question,
                        targeted,
                        needs_release=decision_needs_release,
                        needs_diff=parsed_hints["needs_diff"],
                        extra_numbers=inferred_numbers,
                        topic_terms=extra_terms or (),
                    )
                    if targeted or compound_decision
                    else []
                )
            elif effective_intent:
                focal = historical_passages(
                    package,
                    req.question,
                    effective_intent,
                    targeted,
                    extra_numbers=(
                        None
                        if (intent or has_explicit_target or not inferred_numbers)
                        else [str(n) for n in inferred_numbers]
                    ),
                    needs_diff=parsed_hints["needs_diff"],
                    symbol_hints=parsed_hints["code_symbols"],
                    topic_terms=extra_terms or (),
                )
            else:
                focal = []
            if not focal and full and system == "B" and effective_intent != "decision":
                focal = focused_history_context(
                    package, kind=req.kind, seeds=resolved_seeds, paths=paths, timeline=timeline,
                    question=req.question,
                )
            if focal:
                if effective_intent == "release":
                    candidates = focal
                elif effective_intent == "decision":
                    precise = {(c["source_id"], c["start"], c["end"]) for c in focal}
                    candidates = [*focal, *(c for c in candidates
                                   if (c["source_id"], c["start"], c["end"]) not in precise)]
                else:
                    prioritized = {item["source_id"] for item in focal}
                    candidates = [
                        *focal, *(c for c in candidates if c["source_id"] not in prioritized)
                    ]
            closure_seeds = resolved_seeds or inferred_seeds
            if paths and closure_seeds and CLOSURE.search(question):
                official = official_closure_passages(package, paths, closure_seeds)
                if official:
                    prioritized = {c["source_id"] for c in official}
                    candidates = [
                        *official, *(c for c in candidates if c["source_id"] not in prioritized)
                    ]
                    retrieval_notices.append(
                        "确认 Issue 由某个 PR 关闭时，请引用对应的 GitHub 官方关闭记录。"
                        "PR 正文中的关闭关键字只证明作者的声明。"
                    )
    relation_by_id = {r["id"]: r for r in package["relations"]}
    evidence_by_id = {e["evidence_id"]: e for e in package["evidence"]}
    source_by_id = {s["source_id"]: s for s in (package["sources"] or [])}
    path_evidence_ids = {eid for p in paths for rid in p["relation_ids"]
                         for eid in relation_by_id[rid]["evidence_ids"]}
    timeline_evidence_ids = {
        eid for relation in timeline for eid in relation.get("evidence_ids", [])
    }
    event_evidence = [enrich_evidence(evidence_by_id[eid],
                                     source_by_id[evidence_by_id[eid]["source_id"]])
                      for eid in sorted(path_evidence_ids | timeline_evidence_ids)
                      if eid in evidence_by_id and evidence_by_id[eid]["source_id"] in source_by_id]
    entity_by_id = {e["id"]: e for e in package["entities"]}
    for p in paths:
        p["evidence_ids"] = sorted({eid for rid in p["relation_ids"]
                                    for eid in relation_by_id[rid]["evidence_ids"]})
        p["relations"] = [relation_by_id[r] for r in p["relation_ids"]]
        p["entities"] = [entity_by_id[identity] if identity in entity_by_id else {
            "id": identity, "dataset_id": req.dataset_id, "type": "SourceDocument",
            "properties": {"title": source_by_id.get(identity, {}).get("title")
                           or source_by_id.get(identity, {}).get("kind", "source"),
                           "url": source_by_id.get(identity, {}).get("url", "")},
        } for identity in p["entity_ids"]]
    timeline_entities = [
        {"id": identity, "type": entity_by_id[identity]["type"],
         "properties": {k: v for k, v in entity_by_id[identity]["properties"].items()
                        if k in {"display_name", "title", "path", "tag", "sha", "number",
                                 "login", "qualified_name"}}}
        for identity in sorted({r[k] for r in timeline for k in ("from_id", "to_id")})
        if identity in entity_by_id
    ]
    retrieved.pop("matched_sources", None)
    method_version = METHOD_VERSION + "_full_focal_v5" if full else METHOD_VERSION
    focus_seed_ids = (
        resolved_seeds if (intent or has_explicit_target) else inferred_seeds[:2]
    )
    return dict(request=req.model_dump(), system=system, method_version=method_version,
                query_mode="cypher_subgraph" if use_cypher else "snapshot",
                repo=package["manifest"]["repo"],
                search_intent=intent, inferred_intent=inferred_intent,
                effective_intent=effective_intent,
                inferred_thread_numbers=inferred_numbers,
                focus_seed_ids=focus_seed_ids,
                retrieval_notices=retrieval_notices,
                dataset_fingerprint=package["fingerprint"], seed_ids=seeds,
                status="ok" if supported else "unsupported", candidates=candidates,
                paths=paths, path_evidence=event_evidence, retrieval=retrieved,
                gaps=[*package["manifest"].get("gaps", []), *gaps], timeline=timeline,
                timeline_scope=timeline_scope, timeline_subject_ids=timeline_subject_ids,
                timeline_entities=timeline_entities,
                source_by_id=source_by_id, dataset_dir=package["dataset_dir"],
                timings_ms={"retrieve_graph": round((time.perf_counter() - started) * 1000, 3)})


def _merge_usage(primary: dict | None, secondary: dict | None) -> dict:
    first, second = dict(primary or {}), dict(secondary or {})
    if not second:
        return first
    if not first:
        return second
    merged = {**first}
    for key in ("prompt_tokens", "completion_tokens", "known_usage_attempts", "actual_requests"):
        if key in first or key in second:
            merged[key] = int(first.get(key, 0) or 0) + int(second.get(key, 0) or 0)
    for key in ("charged_upper_cny", "new_charge_upper_cny"):
        if key in first or key in second:
            merged[key] = round(
                float(first.get(key, 0) or 0.0) + float(second.get(key, 0) or 0.0), 6
            )
    return merged


def _dataset_context_for_expansion(dataset_id: str, cfg: dict) -> tuple[str, str] | None:
    if cfg.get("dataset_dir"):
        manifest_path = Path(cfg["dataset_dir"]) / "manifest.json"
        if manifest_path.is_file():
            import json

            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest.get("repo"):
                return manifest["repo"], str(Path(cfg["dataset_dir"]).resolve())
    try:
        with GraphStore(cfg) as store:
            if hasattr(store, "dataset_meta"):
                meta = store.dataset_meta(dataset_id)
                if meta and meta.get("manifest", {}).get("repo"):
                    return meta["manifest"]["repo"], meta["dataset_dir"]
            snap = store.snapshot(dataset_id)
            if snap and snap.get("manifest", {}).get("repo"):
                return snap["manifest"]["repo"], snap["dataset_dir"]
    except Exception:
        return None
    return None


def _maybe_expand_query(req: QueryRequest_v1, cfg: dict, answer_mode: str | None) -> dict:
    if answer_mode == "evidence":
        return {"status": "skipped", "reason": "evidence_mode", "terms": []}
    if cfg.get("query_expansion") is False:
        return {"status": "skipped", "reason": "disabled", "terms": []}
    from historykg.llm.expand import (
        expand_query_terms,
        sanitize_code_symbols,
        sanitize_expansion_keywords,
        sanitize_intent,
        should_expand_query,
    )

    eligible, reason = should_expand_query(
        req.question, kind=req.kind, answer_mode=answer_mode
    )
    if not eligible:
        return {"status": "skipped", "reason": reason, "terms": []}
    custom_expander = cfg.get("query_expander")
    if custom_expander is None:
        if cfg.get("answerer") is not None and cfg.get("query_expansion") is not True:
            return {"status": "skipped", "reason": "injected_answerer", "terms": []}
        if not (cfg.get("budget") or {}).get("ledger_path"):
            return {"status": "skipped", "reason": "missing_budget_ledger", "terms": []}
    ctx = _dataset_context_for_expansion(req.dataset_id, cfg)
    if ctx is None:
        return {"status": "skipped", "reason": "dataset_unavailable", "terms": []}
    repo, dataset_dir = ctx
    if external_github_references(req.question, repo):
        return {"status": "skipped", "reason": "external_project", "terms": []}
    answer_cfg = dict(cfg.get("answer") or {})
    output_root = (
        cfg.get("answer_output_root")
        or answer_cfg.get("output_root")
        or Path(dataset_dir) / "llm"
    )
    try:
        expander = custom_expander or expand_query_terms
        raw = expander(
            dataset_id=req.dataset_id,
            repo=repo,
            question=req.question,
            config=answer_cfg,
            budget=cfg.get("budget") or {},
            output_root=output_root,
        )
        if not isinstance(raw, dict):
            return {"status": "failed", "reason": "invalid_expander_result", "terms": []}
        raw_terms = raw.get("terms") if "terms" in raw else raw.get("keywords") or []
        terms = sanitize_expansion_keywords(raw_terms, repo=repo, question=req.question)
        code_symbols = sanitize_code_symbols(raw.get("code_symbols") or [], repo=repo)
        intent_hint = sanitize_intent(raw.get("intent"))
        return {
            **raw,
            "terms": terms,
            "intent": intent_hint,
            "code_symbols": code_symbols,
            "needs_diff": bool(raw.get("needs_diff")),
            "needs_release": bool(raw.get("needs_release")),
            "needs_official_status": bool(raw.get("needs_official_status")),
        }
    except Exception as exc:
        return {"status": "failed", "error": type(exc).__name__, "terms": []}


def _agent_query(req, cfg, base, mode):
    from .agent import investigate
    from .agent_tools import GraphToolbox

    with GraphStore(cfg) as store:
        graph = store
        meta = store.dataset_meta(req.dataset_id) if hasattr(store, "dataset_meta") else None
        if meta is None:
            meta = graph = store.snapshot(req.dataset_id)
        if meta is None:
            raise ValueError("数据集尚未就绪或不存在")
        manifest = meta["manifest"]
        references = external_github_references(req.question, manifest["repo"])
        if references:
            base.update(status="unsupported", gaps=[{
                "reason": "external_project", "message": "问题引用仓库外对象",
                "references": [ref["url"] for ref in references],
            }], investigation_trace=[])
            return QueryResult_v1(**base)
        dataset_dir = Path(cfg.get("dataset_dir") or meta["dataset_dir"])
        if cfg.get("dataset_dir") and read_json(dataset_dir / "manifest.json") != manifest:
            raise ValueError("输入目录与已冻结图库版本不一致")
        if not meta.get("retrieval_index"):
            raise ValueError("数据集缺少冻结讨论索引，请从冻结包重新导入（load）。")
        scoped_url = verify_index(cfg.get("database_url"), meta["retrieval_index"], req.dataset_id)
        if not has_frozen_sources(scoped_url):
            raise ValueError("数据集缺少冻结原文索引，请从冻结包重新导入（load）。")
        toolbox = GraphToolbox(graph, scoped_url, dataset_dir, manifest=manifest, ablation_mode=mode)
        agent_cfg = cfg.get("agent") or {}
        output_root = (cfg.get("answer_output_root") or agent_cfg.get("output_root")
                       or (cfg.get("answer") or {}).get("output_root") or dataset_dir / "llm")
        result = investigate(req, toolbox, config=cfg, output_root=output_root,
                             max_steps=agent_cfg.get("max_steps", 6), runner=cfg.get("agent_runner"))
    run_id = "query-" + uuid.uuid4().hex
    output = Path(cfg.get("query_output_root") or dataset_dir / "exports" / "queries") / run_id
    base.update(result, run_id=run_id, timeline=[], timeline_entities=[],
                timeline_scope=None, timeline_subject_ids=[],
                artifacts={"query_run": str(output)})
    if dataset_gaps := manifest.get("gaps"):
        base["gaps"].append({
            "reason": "dataset_coverage", "count": len(dataset_gaps),
            "message": "冻结采集和建图缺口详见该数据集 manifest.json",
        })
    write_json(output / "result.json", base)
    return QueryResult_v1(**base)


def query(request, *, config: dict | None = None) -> QueryResult_v1:
    """Return an evidenced answer, or original passages for local lookup."""
    started, cfg = time.perf_counter(), settings(config)
    original = request.model_dump() if hasattr(request, "model_dump") else request
    dataset = original.get("dataset_id", "") if isinstance(original, dict) else ""
    base = dict(dataset_id=dataset, query=original, status="error", claims=[], evidence=[],
                paths=[], gaps=[], timings_ms={}, error=None)
    try:
        try:
            req = _request(request)
        except (ValueError, ValidationError, TypeError) as exc:
            base.update(status="unsupported", gaps=[str(exc)])
            return QueryResult_v1(**base)
        answer_mode = req.filters.get("answer_mode") or cfg.get("answer_mode")
        # Explicit legacy A/B runs and injected single-turn answerers keep their existing path.
        if answer_mode is None and not any(key in cfg for key in ("system", "answerer", "query_expander")):
            answer_mode = "kg_agent"
        if answer_mode in {"kg_agent", "text_agent"}:
            mode = ("text_agent" if answer_mode == "text_agent" else
                    (cfg.get("agent") or {}).get("ablation_mode", answer_mode))
            return _agent_query(req, cfg, base, mode)
        evidence_only = answer_mode in {"evidence", "evidence_only"}
        if evidence_only:
            answer_mode = "evidence"
        expansion = _maybe_expand_query(req, cfg, answer_mode)
        expanded_terms = offline_aliases(req.question) if evidence_only else expansion.get("terms")
        prepared = prepare_query(
            req,
            config=cfg,
            extra_terms=expanded_terms or None,
            query_hints=expansion if expansion.get("status") == "ok" else None,
        )
        timings = dict(prepared["timings_ms"])
        if expansion.get("elapsed_ms") is not None:
            timings["expand_ms"] = expansion["elapsed_ms"]
        base.update(paths=prepared["paths"], evidence=prepared["path_evidence"],
                    gaps=prepared["gaps"], timings_ms=timings)
        portable_evidence = {}
        git_checks = []
        for part in prepared["candidates"]:
            check = part.get("portable_git_check")
            if check is None or part.get("git_check_rank") != 0:
                continue
            source = prepared["source_by_id"][part["source_id"]]
            item = context_evidence(part, req.dataset_id, source)
            item.update(context_note=part["title"], detail_url=part["detail_url"])
            portable_evidence[item["evidence_id"]] = item
            lines = 2 if check == "release_membership" else 1
            git_checks.append({
                "evidence_id": item["evidence_id"],
                "summary": "\n".join(part["quote"].splitlines()[:lines]),
            })
        if git_checks:
            base["git_checks"] = git_checks
            known = {item["evidence_id"] for item in base["evidence"]}
            base["evidence"].extend(
                item for eid, item in portable_evidence.items() if eid not in known
            )
        audit = {k: v for k, v in prepared.items() if k not in {"source_by_id", "dataset_dir"}}
        audit["query_expansion"] = expansion
        run_id = "query-" + uuid.uuid4().hex
        output = Path(cfg.get("query_output_root") or
                      Path(prepared["dataset_dir"]) / "exports" / "queries") / run_id
        if prepared["status"] == "unsupported":
            base["status"] = "unsupported"
        elif not prepared["candidates"]:
            if prepared["timeline"]:
                base["status"] = "ok"
            else:
                base.update(
                    status="empty",
                    gaps=[*base["gaps"], "共同来源池中未找到可用证据"],
                )
        elif answer_mode == "evidence":
            from historykg.llm.answer import render_context

            fragments = render_context(prepared["candidates"])["fragments"][:8]
            matching = {}
            for fragment in fragments:
                source = prepared["source_by_id"][fragment["source_id"]]
                if source["text"][fragment["start"]:fragment["end"]] != fragment["quote"]:
                    raise ValueError("原文检索片段与冻结来源不一致")
                item = context_evidence(fragment, req.dataset_id, source)
                item["context_note"] = fragment.get("title")
                if fragment.get("detail_url"):
                    item["detail_url"] = fragment["detail_url"]
                matching[item["evidence_id"]] = item
            combined = {**matching}
            for item in base["evidence"]:
                combined.setdefault(item["evidence_id"], item)
            base.update(
                status="ok" if combined or prepared["timeline"] else "empty",
                evidence=list(combined.values()),
                lookup_evidence_ids=list(matching),
            )
        else:
            # Injected answerer is for deterministic tests; production always uses P4.
            answerer = cfg.get("answerer")
            if answerer is None:
                from historykg.llm import answer_question
                answerer = answer_question
            answer_cfg = dict(cfg.get("answer") or {})
            if answer_mode == "fast":
                answer_cfg["citation_style"] = "passage_numbers"
            elif answer_mode == "deep":
                answer_cfg["thinking"] = "enabled"
                answer_cfg.setdefault("reasoning_effort", "max")
            if prepared.get("effective_intent") in {"release", "membership", "code"}:
                answer_cfg.setdefault("citation_style", "passage_numbers")
            answer_cfg["context_characters"] = 12000
            if prepared.get("retrieval_notices"):
                answer_cfg["retrieval_notices"] = prepared["retrieval_notices"]
            answer_started = time.perf_counter()
            answer = answerer(
                dataset_id=req.dataset_id,
                repo=prepared.get("repo") or next(iter(prepared["source_by_id"].values()))["repo"],
                question=req.question, context=prepared["candidates"], config=answer_cfg,
                budget=cfg.get("budget") or {},
                output_root=cfg.get("answer_output_root") or answer_cfg.get("output_root")
                or Path(prepared["dataset_dir"]) / "llm",
            )
            base["timings_ms"]["answer_ms"] = round(
                (time.perf_counter() - answer_started) * 1000, 3
            )
            audit["answer"] = answer
            base["usage"] = _merge_usage(answer.get("usage"), expansion.get("usage"))
            base["model_run_id"] = answer.get("run_id")
            if answer["status"] not in {"ok", "empty"}:
                reason = answer.get("error")
                code = reason if reason in {
                    "provider_balance_exhausted", "provider_auth_failed",
                    "missing_deepseek_api_key",
                } else "answer_failed"
                base.update(status="error", error={"code": code,
                                                  "run_id": answer.get("run_id")})
            else:
                evidence = {e["evidence_id"]: e for e in base["evidence"]}
                # Claims may cite only evidence actually visible to the answerer.
                visible = answer.get("context", {}).get("fragments", prepared["candidates"])
                answer_evidence = {}
                for item in answer.get("evidence", []):
                    source = prepared["source_by_id"].get(item["source_id"])
                    if source is None or item["dataset_id"] != req.dataset_id or not (
                        0 <= item["start"] < item["end"] <= len(source["text"])
                        and source["text"][item["start"]:item["end"]] == item["quote"]
                    ):
                        raise ValueError("回答器返回无效来源/引文")
                    if not any(v["source_id"] == item["source_id"]
                               and v["start"] <= item["start"] < item["end"] <= v["end"]
                               for v in visible):
                        raise ValueError("回答器引用了最终上下文不可见的证据")
                    answer_evidence[item["evidence_id"]] = enrich_evidence(item, source)
                    passage = next((
                        c for c in prepared["candidates"] if c.get("detail_url")
                        and c["source_id"] == item["source_id"]
                        and c["start"] <= item["start"] < item["end"] <= c["end"]
                    ), None)
                    if passage:
                        answer_evidence[item["evidence_id"]].update(
                            detail_url=passage["detail_url"], context_note=passage["title"],
                        )
                for claim in answer.get("claims", []):
                    if not claim.get("text") or not claim.get("evidence_ids") or any(
                        eid not in answer_evidence for eid in claim["evidence_ids"]
                    ):
                        raise ValueError("回答断言缺少可见证据")
                evidence.update(answer_evidence)
                displayed = answer.get("claims") or prepared.get("timeline")
                base.update(status="ok" if displayed else "empty",
                            claims=answer.get("claims", []), evidence=list(evidence.values()),
                            gaps=[*base["gaps"], *answer.get("gaps", [])])
                if not base["claims"] and not base["gaps"]:
                    base["gaps"] = ["现有证据不足以支持回答"]
        base["timings_ms"]["total"] = round((time.perf_counter() - started) * 1000, 3)
        base["query_mode"] = prepared.get("query_mode", "snapshot")
        base["run_id"] = run_id
        base["system"] = prepared["system"]
        base["timeline"] = prepared["timeline"]
        base["timeline_scope"] = prepared["timeline_scope"]
        base["timeline_subject_ids"] = prepared["timeline_subject_ids"]
        base["timeline_entities"] = prepared.get("timeline_entities", [])
        if prepared.get("focus_seed_ids"):
            base["focus_seed_ids"] = prepared["focus_seed_ids"]
        expansion_fields = {
            "status", "reason", "terms", "intent", "code_symbols",
            "needs_diff", "needs_release", "needs_official_status",
            "run_id", "elapsed_ms", "cache_hit", "error", "usage",
        }
        base["query_expansion"] = {
            k: v for k, v in expansion.items() if k in expansion_fields
        }
        if "usage" not in base and expansion.get("usage"):
            base["usage"] = dict(expansion["usage"])
        write_json(output / "retrieval.json", audit)
        write_json(output / "result.json", base)
        base["artifacts"] = {"query_run": str(output)}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        base.update(status="error", claims=[], error={"code": "query_validation_or_io",
                                                     "type": type(exc).__name__,
                                                     "message": str(exc)})
    except Exception as exc:
        base.update(status="error", claims=[], error={"code": "query_service",
                                                     "type": type(exc).__name__,
                                                     "message": (
                                                         "图、检索或回答服务失败"
                                                     )})
    return QueryResult_v1(**base)
