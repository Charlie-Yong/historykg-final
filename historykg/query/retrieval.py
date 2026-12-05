"""Deterministic common-source retrieval; graph expansion never adds a new source pool."""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict

from historykg import collector
from historykg.ids import evidence_id
from historykg.ingest.github import discussion_mapping
from historykg.ingest.index import SEARCH_BACKEND, SEARCH_METHOD, repo_terms
from historykg.query.frozen_index import (
    fetch_frozen_sources,
    frozen_source_ids,
    lexical_candidate_sources,
)

METHOD_VERSION = "p2_query_v1.4.2_historykg_discussion_v1"
STOPWORDS = set("a an the is are was were to of for in on and or with what why how does did "
                "this that it which when where please tell explain "
                "pr prs issue issues pull request github".split())
SOFTWARE_ALIASES = {
    "时间戳": ("timestamp",), "签名": ("sign", "signature"),
    "构建": ("build", "pyproject", "setup"), "弃用": ("deprecate", "deprecated"),
    "合并": ("merge", "merged"), "正式版": ("release",), "许可证": ("license",),
    "轮换": ("rotation", "rotate"), "时区": ("timezone",),
}


def offline_aliases(question: str) -> list[str]:
    return [term for phrase, terms in SOFTWARE_ALIASES.items() if phrase in question
            for term in terms]


ISO_TIMESTAMP_PATTERN = re.compile(
    r"\b\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:\d{2})\b", re.IGNORECASE
)
CODE_KINDS = {"code"}
DISCUSSION_KINDS = {
    "comment", "issue_body", "pr_body", "review", "review_comment"
}
PATH_PATTERN = re.compile(
    r"(?<![\w/])(?:[\w.-]+/)+[\w.-]+\.(?:py|pyi|js|jsx|ts|tsx|go|rs|java|kt|rb|php|c|h|"
    r"cc|cpp|hpp|md|rst|toml|ya?ml|json)(?![\w.])",
    re.IGNORECASE,
)
SHA_PATTERN = re.compile(r"\b[0-9a-f]{7,40}\b", re.IGNORECASE)
NUMBER_PATTERN = re.compile(
    r"(?:#\s*(\d+)|\b(?:issue|pull\s+request|pr)\s*#?\s*(\d+))(?![a-z0-9_])",
    re.IGNORECASE,
)
GITHUB_OBJECT_PATTERN = re.compile(
    r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/"
    r"(issues|pull)/([0-9]+)"
    r"(?=$|[/?#\s)\].,;:，。；：！？、（）【】《》\u3400-\u9fff])",
    re.IGNORECASE,
)
EXTENDED_SUBJECT_TYPES = {"Developer", "Function"}
DISCUSSION_FOCUS_PATTERN = re.compile(
    r"合并|合入|合进|提交|关闭|关掉|提案|提议|讨论|决策|决定|拒绝|为什么|为何|"
    r"\b(?:pr|pull\s+request|issue|merg(?:e[ds]?|ing)|clos(?:e[sd]?|ing)|"
    r"proposal|decision|why|rejected?)\b",
    re.IGNORECASE,
)


def tokens(
    text: str,
    *,
    repo: str | None = None,
    extra_terms: list[str] | tuple[str, ...] | set[str] | None = None,
) -> set[str]:
    cleaned_text = ISO_TIMESTAMP_PATTERN.sub(" ", text)
    words = set(re.findall(r"[a-z_][a-z_0-9.]*|\d+", cleaned_text.lower())) - STOPWORDS
    for run in re.findall(r"[\u3400-\u9fff]+", cleaned_text):
        words.update(run[i:i + 2] for i in range(max(1, len(run) - 1)))
    if extra_terms:
        for term in extra_terms:
            cleaned = str(term).strip().lower()
            if len(cleaned) >= 2 and cleaned not in STOPWORDS:
                words.add(cleaned)
    if repo:
        filtered = words - repo_terms(repo)
        if filtered:
            words = filtered
    return words


DECISION_TOPIC_STOPWORDS = set(
    "project history decision decisions why remove removed removal rejected reject change "
    "changed proposal proposals feature features was did has have authentication auth token "
    "library standard module repository give find what some which reason reasons how pr "
    "issue".split()
)


def decision_terms(question: str, *, repo: str | None = None) -> set[str]:
    """Normalize concrete topic words uniformly for all repositories without hardcoding."""
    raw = re.findall(r"[a-z_][a-z_0-9.-]*", question.lower())
    blocked = STOPWORDS | DECISION_TOPIC_STOPWORDS | repo_terms(repo)
    terms = set()
    for token in raw:
        cleaned = token.strip(".-")
        if len(cleaned) <= 1 or cleaned in blocked:
            continue
        terms.add(cleaned)
        stripped = cleaned.strip("_")
        if len(stripped) > 2 and stripped not in blocked:
            terms.add(stripped)
        if "." in cleaned or "-" in cleaned:
            for part in re.split(r"[.-]+", cleaned):
                part_stripped = part.strip("_")
                if len(part_stripped) > 1 and part_stripped not in blocked:
                    terms.add(part_stripped)
    return terms



def github_object_references(text: str) -> list[dict]:
    """Return explicit GitHub issue/PR references without treating bare numbers as URLs."""
    references, seen = [], set()
    for owner, name, kind, number in GITHUB_OBJECT_PATTERN.findall(text):
        repo = f"{owner}/{name}".casefold()
        identity = (repo, kind.casefold(), int(number))
        if identity in seen:
            continue
        seen.add(identity)
        references.append({
            "repo": repo,
            "kind": kind.casefold(),
            "number": int(number),
            "url": f"https://github.com/{owner}/{name}/{kind.lower()}/{int(number)}",
        })
    return references


def external_github_references(text: str, repo: str) -> list[dict]:
    expected = repo.casefold()
    return [reference for reference in github_object_references(text)
            if reference["repo"] != expected]


def lexical_score(
    question: str,
    source: dict,
    *,
    repo: str | None = None,
    extra_terms: list[str] | tuple[str, ...] | set[str] | None = None,
    title_weight: int = 2,
) -> float:
    terms = tokens(question, repo=repo, extra_terms=extra_terms)
    text = source["text"].lower()
    title = str(source.get("title", "")).lower()
    origin = source["origin_key"].lower()
    return sum(1 + min(text.count(t), 3) + title_weight * (t in title) + (t in origin)
               for t in terms if t in text or t in title or t in origin)


def direct_affinity(
    question: str,
    source: dict,
    *,
    repo: str | None = None,
    extra_terms: list[str] | tuple[str, ...] | set[str] | None = None,
) -> int:
    """Rank the source type that can directly answer an explicitly scoped question."""
    terms = tokens(question, repo=repo, extra_terms=extra_terms)
    title = str(source.get("title", "")).lower()
    origin = source["origin_key"].lower()
    text = source["text"].lower()
    matched = sum(term in text or term in title or term in origin for term in terms)
    score = min(matched, 8) * 2
    kind = source["kind"]
    paths = [value.lower() for value in PATH_PATTERN.findall(question)]
    shas = [value.lower() for value in SHA_PATTERN.findall(question)]
    numbers = {
        first or second for first, second in NUMBER_PATTERN.findall(question)
    }
    if paths or shas:
        if kind in CODE_KINDS:
            score += 20
        elif kind in DISCUSSION_KINDS:
            score -= 4
    else:
        if kind in DISCUSSION_KINDS:
            score += 16
        elif kind == "api_response":
            score -= 12
        elif kind in CODE_KINDS:
            score -= 6
    if numbers and any(
        re.search(rf"(?<!\d){re.escape(number)}(?!\d)", origin)
        for number in numbers
    ):
        score += 20
    if any(path in origin for path in paths):
        score += 40
    if any(sha in origin for sha in shas):
        score += 40
    return score


def subject_records(package: dict) -> list[dict]:
    """Include additive subjects even before P1 materializes subjects.jsonl."""
    subjects = [dict(subject) for subject in package.get("subjects", [])]
    seen = {subject["subject_id"] for subject in subjects}
    evidence = {item["evidence_id"]: item for item in package.get("evidence", [])}
    for entity in package.get("entities", []):
        if entity["type"] not in EXTENDED_SUBJECT_TYPES or entity["id"] in seen:
            continue
        props = entity["properties"]
        if entity["type"] == "Developer":
            display = props.get("display_name") or props.get("name") or props.get("login")
            logins = props.get("logins")
            aliases = [
                props.get("login"),
                props.get("display_name"),
                props.get("name"),
                props.get("github_user_id"),
                props.get("github_id"),
                *(logins if isinstance(logins, list) else []),
            ]
        else:
            qualified_name = props.get("qualified_name")
            name = props.get("name")
            display = qualified_name or name or props.get("path")
            aliases = [
                qualified_name,
                name,
                props.get("path"),
                f"{props.get('path')}::{qualified_name}"
                if props.get("path") and qualified_name else None,
            ]
        subjects.append(
            {
                "subject_id": entity["id"],
                "repo": entity["repo"],
                "entity_type": entity["type"],
                "display_name": str(display or entity["id"]),
                "aliases": sorted({
                    str(value) for value in aliases
                    if isinstance(value, (str, int)) and not isinstance(value, bool) and value
                }),
                "source_ids": sorted(
                    {
                        evidence[eid]["source_id"]
                        for eid in entity.get("evidence_ids", [])
                        if eid in evidence
                    }
                ),
            }
        )
    return subjects


def resolve_seeds(question: str, package: dict, supplied: list[str]) -> tuple[list[str], list]:
    entities = {e["id"]: e for e in package["entities"]}
    if any(seed not in entities for seed in supplied):
        raise ValueError("seed_ids包含本数据集不存在的实体")
    if supplied:
        return sorted(set(supplied)), []
    repo = package["manifest"]["repo"]
    gaps, seeds = [], set()
    local_numbers = {int(a or b) for a, b in NUMBER_PATTERN.findall(question)}
    for reference in github_object_references(question):
        if reference["repo"] == repo.casefold():
            local_numbers.add(reference["number"])
        else:
            gaps.append({
                "reason": "external_project",
                "message": (
                    "问题明确引用仓库外对象；"
                    "本数据集不包含该仓库的事实"
                ),
                "references": [reference["url"]],
            })
    for entity in entities.values():
        if entity["type"] in {"Issue", "PullRequest"} and int(
            entity["properties"].get("number", entity["key"])
        ) in local_numbers:
            seeds.add(entity["id"])
    has_code_ref = bool(PATH_PATTERN.findall(question) or SHA_PATTERN.findall(question))
    discussion_focus = bool(DISCUSSION_FOCUS_PATTERN.search(question))
    ranked = []
    for subject in subject_records(package):
        labels = [subject["display_name"], *subject.get("aliases", [])]
        labels = [str(s) for s in labels if s and not str(s).isdigit()]
        matches = [len(s) for s in labels if s.casefold() in question.casefold()]
        score = max(matches, default=0)
        if score:
            ranked.append((score, subject.get("entity_type", ""), subject["subject_id"]))
    if ranked:
        best = max(score for score, _, _ in ranked)
        best_rows = [(etype, identity) for score, etype, identity in ranked if score == best]
        if not has_code_ref and discussion_focus:
            # Historical file snapshots carry class-name aliases across many commits and
            # must not crowd out PR/Issue/Decision seeds on proposal/merge questions.
            best_rows = [(etype, identity) for etype, identity in best_rows if etype != "File"]
        type_order = (
            {"File": 0, "Function": 1, "PullRequest": 2, "Issue": 3, "Developer": 4, "Project": 5}
            if has_code_ref
            else {
                "PullRequest": 0, "Issue": 1, "Developer": 2,
                "Project": 3, "Function": 4, "File": 5,
            }
        )
        best_rows.sort(key=lambda item: (type_order.get(item[0], 9), item[1]))
        selected = []
        file_count = 0
        max_total = 4 if (not has_code_ref and discussion_focus) else 8
        for etype, identity in best_rows:
            if not has_code_ref and etype == "File":
                if file_count >= 2:
                    continue
                file_count += 1
            selected.append(identity)
            if len(selected) >= max_total:
                break
        if len(best_rows) > 1:
            gaps.append(
                "主体匹配多个已采记录，返回候选范围；"
                "未声称主体已唯一确定"
            )
        return list(dict.fromkeys([*sorted(seeds), *selected])), gaps
    return sorted(seeds), gaps


def retrieve(question: str, package: dict, *, database_url: str | None,
             limit: int = 20, scoped_url: str | None = None,
             extra_terms: list[str] | tuple[str, ...] | None = None,
             prioritize_titles: bool = False) -> dict:
    repo = package["manifest"]["repo"]
    cleaned_extra = [str(t).strip().lower() for t in (extra_terms or ()) if str(t).strip()]
    search_query = f"{question} {' '.join(cleaned_extra)}" if cleaned_extra else question
    raw = collector.search_history(repo, search_query,
                                   database_url=database_url, limit=10)
    if raw["status"] not in {"ok", "empty"}:
        raise RuntimeError("讨论检索失败，不能当作成功空结果")
    if package.get("sources") is not None:
        sources = {s["source_id"]: s for s in package["sources"]}
        visible_source_ids = sorted(sources)
        candidate_sources = list(sources.values())
    elif scoped_url is not None:
        visible_source_ids = frozen_source_ids(scoped_url)
        candidate_list = lexical_candidate_sources(
            scoped_url, tokens(question, repo=repo, extra_terms=cleaned_extra)
        )
        sources = {s["source_id"]: s for s in candidate_list}
        if prioritize_titles:
            for source in fetch_frozen_sources(scoped_url, kinds=["pr_body", "issue_body"]):
                if lexical_score(question, source, repo=repo, extra_terms=cleaned_extra,
                                 title_weight=10):
                    sources[source["source_id"]] = source
        if raw.get("hits"):
            hit_origins = sorted({
                f"{repo}:{h['source_type']}:{h['source_id']}"
                for h in raw["hits"]
            })
            for s in fetch_frozen_sources(scoped_url, origin_keys=hit_origins):
                sources[s["source_id"]] = s
        candidate_sources = list(sources.values())
    else:
        sources = {}
        visible_source_ids = []
        candidate_sources = []

    mapping = defaultdict(list)
    for source in sources.values():
        m = discussion_mapping(source)
        if m:
            mapping[(int(m["number"]), m["source_type"], str(m["source_id"]))].append(
                source["source_id"]
            )
    ranks, origins = defaultdict(float), defaultdict(set)
    mapped_hits = []
    for rank, hit in enumerate(raw.get("hits", []), 1):
        if hit.get("repo") != repo:
            raise ValueError("讨论检索返回了跨仓库命中")
        kind = hit["source_type"]
        for sid in mapping.get((int(hit["number"]), kind, str(hit["source_id"])), []):
            ranks[sid] += 1 / (60 + rank)
            origins[sid].add("discussion_keywords")
            mapped_hits.append({"rank": rank, "source_id": sid, "hit": hit})
    lexical = sorted(
        (
            (lexical_score(question, s, repo=repo, extra_terms=cleaned_extra, title_weight=(
                10 if prioritize_titles and s["kind"] in {"pr_body", "issue_body"} else 2
            )), s["source_id"])
            for s in candidate_sources
        ),
        key=lambda item: (-item[0], item[1]),
    )
    for rank, (_score, sid) in enumerate((item for item in lexical if item[0] > 0), 1):
        ranks[sid] += 1 / (60 + rank)
        origins[sid].add("common_source_lexical")
    if prioritize_titles:
        terms = tokens(question, repo=repo, extra_terms=cleaned_extra)
        official_titles = {}
        for source in candidate_sources:
            if source["kind"] in {"pr_body", "issue_body"}:
                hits = sum(term in (source.get("title") or "").casefold() for term in terms)
                if hits:
                    sid = source["source_id"]
                    ranks[sid] += 0.025 * hits
                    origins[sid].add("official_discussion_title")
                    if scoped_url and not source["text"].strip():
                        mapping = discussion_mapping(source)
                        if mapping and (number := mapping.get("number")):
                            endpoint = "pulls" if source["kind"] == "pr_body" else "issues"
                            url = f"https://api.github.com/repos/{repo}/{endpoint}/{number}"
                            official_titles[url] = ranks[sid]
        if official_titles:
            for source in fetch_frozen_sources(scoped_url, urls=sorted(official_titles)):
                if source["kind"] == "api_response":
                    sid = source["source_id"]
                    sources[sid] = source
                    ranks[sid] = max(ranks[sid], official_titles[source["url"]])
                    origins[sid].add("official_discussion_title")
    ordered = sorted(ranks, key=lambda sid: (-ranks[sid], sid))[:limit]
    backend_info = {"discussion": SEARCH_BACKEND, "discussion_method": SEARCH_METHOD,
                    "adapter": "fixed_lexical_rrf_v1",
                    "visible_source_ids": visible_source_ids}
    if cleaned_extra:
        backend_info["expansion_terms"] = cleaned_extra
    return {"source_ids": ordered, "scores": dict(ranks),
            "origins": {k: sorted(v) for k, v in origins.items()},
            "raw_discussion": raw, "mapped_hits": mapped_hits,
            "matched_sources": {sid: sources[sid] for sid in ordered if sid in sources},
            "backend": backend_info}


def rank_history_threads(question, sources, extra_terms=(), raw_keywords=(), patches=None):
    """Prefer a focused title and opening post over boilerplate found in long dependency diffs."""
    repo = sources[0]["repo"] if sources else None
    stats_noise = {
        "github", "official", "release", "version", "earliest", "evidence", "merge",
        "change", "patch", "commit", "changed", "original", "replacement", "source", "line",
        "topic", "discussion", "history", "end", "time",
    }

    def vocabulary(text):
        words = re.findall(r"[a-z][a-z0-9_.-]+", text.casefold())
        out = {w.strip(".-") for w in words}
        for word in words:
            if word.endswith("ing") and len(word) > 5:
                stem = word[:-3]
                out.add(stem.rstrip(stem[-1]) + stem[-1])
                out.add(stem + "e")
            elif word.endswith("es") and len(word) > 4:
                out.update((word[:-1], word[:-2]))
            elif word.endswith("s") and len(word) > 3:
                out.add(word[:-1])
            elif word.endswith("ed") and len(word) > 4:
                out.update((word[:-1], word[:-2]))
        return out - STOPWORDS - stats_noise - repo_terms(repo)

    terms = vocabulary(f"{question} {' '.join(extra_terms)} {' '.join(raw_keywords)}")
    terms = {t for t in terms if len(t) > 2}
    if not terms:
        return []
    phrases = {
        phrase.casefold().strip()
        for phrase in raw_keywords
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_. -]{3,46}", phrase)
        and " " in phrase and vocabulary(phrase)
    }
    scored = []
    frequency = Counter()
    for source in sources:
        thread = discussion_mapping(source)
        title = str(source.get("title") or "")
        if not thread or not title:
            continue
        opening = source["text"][:1800]
        title_vocab = vocabulary(title)
        in_title = title_vocab & terms
        in_body = (vocabulary(opening) & terms) - in_title
        patch = ""
        if patches and source["kind"] == "pr_body":
            patch = patches.get(int(thread["number"]), "")
        in_patch = (vocabulary(patch.replace("_", " ")) & terms) - in_title - in_body
        frequency.update(in_title | in_body | in_patch)
        scored.append((source, thread, title, opening, in_title, in_body, in_patch))
    weights = {t: 1 + math.log((1 + len(scored)) / (1 + n)) for t, n in frequency.items()}
    ranked = []
    for source, thread, title, opening, in_title, in_body, in_patch in scored:
        if not (in_title or in_body or in_patch):
            continue
        score = 4 * sum(weights[t] for t in sorted(in_title)) + sum(
            weights[t] for t in sorted(in_body)
        )
        score += 1.5 * sum(weights[t] for t in sorted(in_patch))
        score += 7 * sum(phrase in title.casefold() for phrase in phrases)
        score += 2 * sum(phrase in opening.casefold() for phrase in phrases)
        if ("[bot]" in str(source.get("author")).casefold()
                or re.match(r"(?i)^(?:\[[^]]+\]\s*)?bump\b", title)):
            score *= 0.35
        ranked.append((score, source["source_id"], int(thread["number"])))
    return [n for _, _, n in sorted(ranked, key=lambda row: (-row[0], row[1]))]


def seed_from_sources(package: dict, source_ids: list[str], *, limit: int = 8) -> list[str]:
    order = {sid: i for i, sid in enumerate(source_ids)}
    ranked = []
    if package.get("entities") and package.get("evidence"):
        evidence = {e["evidence_id"]: e for e in package["evidence"]}
        for entity in package["entities"]:
            source_ranks = [order[evidence[e]["source_id"]] for e in entity["evidence_ids"]
                            if e in evidence and evidence[e]["source_id"] in order]
            if source_ranks:
                ranked.append((min(source_ranks), entity["id"]))
        return [identity for _, identity in sorted(ranked)[:limit]]
    for subject in package.get("subjects", []):
        source_ranks = [order[sid] for sid in subject.get("source_ids", []) if sid in order]
        if source_ranks:
            ranked.append((min(source_ranks), subject["subject_id"]))
    return [identity for _, identity in sorted(ranked)[:limit]]


def graph_sources(package: dict, paths: list[dict]) -> list[str]:
    entities = {e["id"]: e for e in package["entities"]}
    relations = {r["id"]: r for r in package["relations"]}
    evidence = {e["evidence_id"]: e for e in package["evidence"]}
    if package.get("sources") is not None:
        sources = {s["source_id"] for s in package["sources"]}
    else:
        sources = set(package.get("visible_source_ids") or [])
    ordered = []
    for path in paths:
        for record in [*(relations[r] for r in path["relation_ids"] if r in relations),
                       *(entities[e] for e in path["entity_ids"] if e in entities)]:
            ordered.extend(
                evidence[e]["source_id"] for e in record["evidence_ids"] if e in evidence
            )
        ordered.extend(s for s in path["entity_ids"] if s in sources)
    return list(dict.fromkeys(ordered))


def context_candidates(package: dict, retrieval: dict, expansion: list[str], *,
                       question: str = "", limit: int = 40,
                       extra_terms: list[str] | tuple[str, ...] | None = None) -> list[dict]:
    scores = dict(retrieval["scores"])
    for rank, sid in enumerate(expansion, 1):
        scores[sid] = scores.get(sid, 0) + 1 / (60 + rank)
    sources = {s["source_id"]: s for s in package["sources"]}
    repo = (package.get("manifest") or {}).get("repo")
    candidates = []
    # A/B share this direct relevance ordering; graph expansion changes only the
    # second key and can add a source, rather than promote generic API/code noise.
    ordered = sorted(
        (sid for sid in scores if sid in sources),
        key=lambda sid: (
            -direct_affinity(question, sources[sid], repo=repo, extra_terms=extra_terms),
            -scores[sid],
            sid,
        ),
    )
    for sid in ordered[:limit]:
        source = sources[sid]
        if not source["text"]:
            continue
        # Full frozen text is a candidate. P4's common renderer owns final clipping.
        candidate = {k: source.get(k) for k in ("source_id", "url", "author", "title")}
        candidate.update(start=0, end=len(source["text"]), quote=source["text"],
                         time=source["occurred_at"])
        candidates.append(candidate)
    return candidates


def history_scope_seeds(question: str, kind: str, package: dict) -> list[str]:
    """Resolve named release tags and exact file revisions in the full history."""
    entities = package["entities"]
    if kind == "timeline":
        hits = []
        for entity in entities:
            if entity["type"] != "Release":
                continue
            tag = entity["properties"].get("tag")
            if tag and re.search(r"\d", tag) and ("." in tag or tag.lower().startswith("v")):
                match = re.search(
                    rf"(?<![a-z0-9_.]){re.escape(tag)}(?![a-z0-9_.])", question, re.I,
                )
                if match:
                    hits.append((match.start(), entity["id"]))
        return [identity for _, identity in sorted(hits)]
    if kind not in {"dependencies", "compare"}:
        return []
    paths = {path.lower() for path in PATH_PATTERN.findall(question)}
    shas = {sha.lower() for sha in SHA_PATTERN.findall(question)}
    if not paths or not shas:
        return []
    scoped = sorted(
        e["id"] for e in entities if e["type"] == "File"
        and e["properties"].get("path", "").lower() in paths
        and any(e["properties"].get("commit_sha", "").lower().startswith(sha) for sha in shas)
    )
    if kind == "compare" and len(scoped) != 2:
        return []
    return scoped


def focused_history_context(package, *, kind, seeds, paths, timeline, question):
    """Lead large-repo queries with short, exact spans tied to the queried subjects."""
    if kind not in {"search", "trace", "timeline"}:
        return []
    entities = {e["id"]: e for e in package["entities"]}
    sources = {s["source_id"]: s for s in package["sources"]}
    evidence = {e["evidence_id"]: e for e in package["evidence"]}
    fragments, seen = [], set()

    def add(source, start, end):
        identity = (source["source_id"], start, end)
        if start >= end or identity in seen:
            return
        seen.add(identity)
        fragments.append({
            **{k: source.get(k) for k in ("source_id", "url", "author", "title")},
            "start": start, "end": end, "quote": source["text"][start:end],
            "time": source["occurred_at"],
        })

    # The original relationship binds these excerpts to the exact merge/Release.
    def add_relation(relation):
        for eid in relation["evidence_ids"]:
            e = evidence[eid]
            source = sources[e["source_id"]]
            start, end = e["start"], e["end"]
            if relation["type"] == "MergedAs" and source["kind"] == "api_response":
                needle = '\n  "merge_commit_sha":'
                hit = source["text"].find(needle, start, end)
                if hit != -1:
                    start, end = hit + 1, min(end, hit + 450)
            elif relation["type"] == "HasRelease" and source["kind"] == "api_response":
                tag = entities.get(relation["to_id"], {}).get("properties", {}).get("tag")
                if tag is not None:
                    needle = '"tag_name": ' + json.dumps(tag, ensure_ascii=False)
                    hit = source["text"].find(needle, start, end)
                    if hit != -1:
                        start = max(start, hit - 430)
                        end = min(end, hit + len(needle) + 1)
            add(source, start, min(end, start + 1150))

    if kind == "timeline":
        for relation in timeline[:6]:
            add_relation(relation)
        return fragments

    selected = {identity: entities[identity] for identity in seeds if identity in entities}
    if kind == "trace":
        wanted = {rid for path in paths for rid in path["relation_ids"]}
        relations = {r["id"]: r for r in package["relations"] if r["id"] in wanted}
        merges = [r for r in relations.values()
                  if r["type"] == "MergedAs" and r["from_id"] in selected]
        commits = {r["to_id"] for r in merges}
        changes = [r for r in relations.values()
                   if r["type"] == "Touches" and r["from_id"] in commits]
        for relation in (merges + changes)[:6]:
            add_relation(relation)

    threads = {e["properties"].get("number", e["key"]) for e in selected.values()
               if e["type"] in {"Issue", "PullRequest"}}
    if len(threads) == 1:
        pool = [s for s in sources.values() if s["kind"] in DISCUSSION_KINDS and s["text"]
                and (discussion_mapping(s) or {}).get("number") in threads]
        ranked = sorted(pool, key=lambda s: (
            s["trust_tier"] != "authoritative", -lexical_score(question, s), s["source_id"],
        ))
        for source in ranked[:4]:
            add(source, 0, min(len(source["text"]), 1800))
    return fragments


def enrich_evidence(item: dict, source: dict) -> dict:
    return {**item, "url": source["url"], "author": source["author"],
            "time": source["occurred_at"], "text_sha256": source["text_sha256"],
            "source_kind": source["kind"], "trust_tier": source["trust_tier"]}


def context_evidence(fragment: dict, dataset: str, source: dict) -> dict:
    return enrich_evidence({
        **{k: fragment[k] for k in ("source_id", "start", "end", "quote")},
        "dataset_id": dataset,
        "evidence_id": evidence_id(source["repo"], fragment["source_id"], fragment["start"],
                                   fragment["end"], fragment["quote"]),
    }, source)
