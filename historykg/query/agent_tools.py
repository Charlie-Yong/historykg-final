"""Read-only graph navigation and exact frozen passages for one investigation."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import cached_property
from typing import Literal

from pydantic import ConfigDict, validate_call

from historykg.contracts import ENTITY_TYPES
from historykg.ingest.github import discussion_mapping
from historykg.io import graphql_issue_closed_by

from .frozen_git import SHA, default_branch_sha, git_receipts, other_tag_checks, release_checks
from .frozen_index import fetch_frozen_sources, fetch_git_diff_sources, lexical_candidate_sources
from .history_evidence import _ancestry_record, _array_objects, _index_git_ancestry, instant
from .retrieval import STOPWORDS, offline_aliases, tokens

THREAD_REF = re.compile(r"(PR|Issue)\s*#\s*(\d+)", re.I)
THREAD_KINDS = {"PR": "PullRequest", "Issue": "Issue"}
DISCUSSION_KINDS = ["pr_body", "issue_body", "comment", "review", "review_comment"]
STATUS_FIELDS = ("state", "merged", "merged_at", "closed_at", "merge_commit_sha")
RELEASE_FIELDS = ("tag_name", "name", "created_at", "published_at", "draft", "prerelease", "html_url")
DISCUSSION_COUNT_KEYS = dict(pr_body="body", issue_body="body", comment="comments",
                             review="reviews", review_comment="review_comments")
DISCUSSION_NOTE = "以冻结讨论池实际条数为准，不以 API 计数字段推定缺失。"
NAVIGATION_EDGES = ("Closes", "ClaimsToClose", "ABOUT")
JSON_SEPARATOR = re.compile(r"[\s,]*")
JSON_COLON = re.compile(r"[\s:]*")
TOPIC_NOISE = set(
    "repository repo project original official evidence history change changes changed "
    "details detail reason about search lookup question patch commit merge merged release "
    "version bug fix update support add remove bump".split()
)
EDGE_SOURCES = {
    "Closes": "官方API", "ClaimsToClose": "文本声称", "MergedAs": "官方API",
    "Touches": "Git实证", "ReachableIn": "Git实证", "HasRelease": "官方API",
    "ABOUT": "LLM抽取", "EVIDENCED_BY": "LLM抽取", "Defines": "AST静态",
    "Imports": "AST静态", "ChangesTo": "Git实证", "MentionsPR": "文本声称",
    "Authored": "官方API", "Merged": "官方API",
}
TOOL_ARGUMENTS = {
    "search_graph": ("queries", "kinds?", "limit?"),
    "inspect_graph_entity": ("entity_refs", "depth?", "offset?"),
    "read_source": ("targets", "max_chars_per_target?", "offset?"),
    "check_git_evidence": ("targets", "include_patch?", "max_patch_chars?", "offset?"),
    "list_project_inventory": ("scope", "pattern?", "offset?"),
}


def _thread_ref(value):
    match = THREAD_REF.fullmatch(value)
    if match:
        prefix, number = match.groups()
        return ("PR" if prefix.lower() == "pr" else "Issue", int(number))
    return None


def _file_ref(value):
    path, _, revision = value.rpartition("@")
    if re.fullmatch(r"[0-9a-fA-F]{7,40}", revision):
        return path, revision.lower()
    return value, None


def _ref(entity):
    props, kind = entity["properties"], entity["type"]
    if kind in {"PullRequest", "Issue"} and props.get("number") is not None:
        return f"{'PR' if kind == 'PullRequest' else 'Issue'}#{props['number']}"
    key = {"Release": "tag", "Commit": "sha", "File": "path", "Function": "qualified_name"}.get(kind)
    if value := props.get(key):
        return f"{kind}:{value}"
    return entity["id"]


def _kind(value):
    key = value.replace("_", "").casefold().removesuffix("s")
    return next((kind for kind in ENTITY_TYPES if kind.casefold() == key),
                "PullRequest" if key == "pr" else value)


def _fields(source, start=0):
    """Yield exact top-level key/value spans, including the key in the quotation."""
    text = source["text"]
    decoder = json.JSONDecoder()
    position = text.find("{", start) + 1
    if position == 0:
        return
    while position < len(text):
        position = JSON_SEPARATOR.match(text, position).end()
        if position == len(text) or text[position] == "}":
            break
        key, end = decoder.raw_decode(text, position)
        value_start = JSON_COLON.match(text, end).end()
        value, value_end = decoder.raw_decode(text, value_start)
        yield key, value, position, value_end
        position = value_end


def _terms(query, repo):
    parts = tokens(query, repo=repo, extra_terms=offline_aliases(query))
    parts.update(re.findall(r"[\w.-]+(?:/[\w.-]+)+", query.casefold(), re.ASCII))
    concrete = parts - STOPWORDS - TOPIC_NOISE
    return concrete or (parts & {"release", "version", "merge", "commit", "patch"})


def _matches(term, text):
    if term.isascii() and term.replace("_", "").isalnum():
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text))
    return term in text


def _properties_text(entity):
    return " ".join(str(entity["properties"].get(key, "")) for key in (
        "title", "statement", "action", "status", "subject", "path", "name", "qualified_name",
        "tag", "sha", "login", "display_name", "aliases", "kind",
    )).casefold()


class GraphToolbox:
    """Use a live GraphStore or a validated offline package with the same records."""

    def __init__(self, graph, scoped_url, dataset_dir, *, manifest,
                 ablation_mode: Literal["kg_agent", "text_agent"] = "kg_agent"):
        if ablation_mode not in {"kg_agent", "text_agent"}:
            raise ValueError("未知消融模式")
        self.graph = graph
        self.scoped_url = scoped_url
        self.dataset_dir = dataset_dir
        self.dataset_id = manifest["dataset_id"]
        self.repo = manifest["repo"]
        self.head = default_branch_sha(dataset_dir, manifest)
        self.ablation_mode = ablation_mode
        self.evidence_pool: list[dict] = []
        self.source_by_id: dict[str, dict] = {}
        self._passage_ids: dict[tuple, int] = {}
        self.paths: dict[tuple, dict] = {}
        self.path_evidence: dict[str, dict] = {}

    @property
    def tools(self):
        return {name: args for name, args in TOOL_ARGUMENTS.items()
                if self.ablation_mode == "kg_agent" or name != "inspect_graph_entity"}

    def execute(self, name, args):
        if name not in self.tools:
            raise ValueError("当前模式无此工具")
        return getattr(self, name)(**args)

    @cached_property
    def receipts(self):
        return git_receipts(self.dataset_dir, dataset_id=self.dataset_id, repo=self.repo)

    @cached_property
    def frozen_head(self):
        heads = {sha for sha, check in self.receipts if check.startswith("file_snapshot:")}
        return self.head or (next(iter(heads)) if len(heads) == 1 else None)

    def _sources(self, **filters):
        return fetch_frozen_sources(self.scoped_url, **filters)

    @cached_property
    def _receipts_by_id(self):
        return {source["source_id"]: source for source in self.receipts.values()}

    def _passage(self, source, start, end, **metadata):
        if not 0 <= start < end <= len(source["text"]):
            raise ValueError("冻结原文区间无效")
        if (source["dataset_id"], source["repo"]) != (self.dataset_id, self.repo):
            raise ValueError("证据来源超出本次冻结库")
        sid = source["source_id"]
        key = (sid, start, end)
        known_source = self.source_by_id.setdefault(sid, source)
        quote = source["text"][start:end]
        if known_source["text"][start:end] != quote:
            raise ValueError("相同来源的原文不一致")
        if key not in self._passage_ids:
            number = len(self.evidence_pool) + 1
            self._passage_ids[key] = number
            self.evidence_pool.append({
                "passage_id": number, "source_id": sid, "start": start, "end": end, "quote": quote,
                "kind": source["kind"], "url": source["url"], "trust_tier": source["trust_tier"],
                "title": source.get("title"), "time": source.get("occurred_at"),
            })
        return {**self.evidence_pool[self._passage_ids[key] - 1], **metadata}

    @cached_property
    def _thread_records(self):
        prefix = f"https://api.github.com/repos/{self.repo}/"
        pattern = re.compile(re.escape(prefix) + r"(pulls|issues)/(\d+)")
        records = defaultdict(list)
        for source in sorted(self._sources(url_prefixes=[prefix + "pulls/", prefix + "issues/"]),
                             key=lambda source: (source["retrieved_at"], source["source_id"]),
                             reverse=True):
            match = pattern.fullmatch(source["url"])
            if source["kind"] == "api_response" and match:
                endpoint, number = match.groups()
                data = json.loads(source["text"])
                if isinstance(data, dict) and data.get("number") == int(number):
                    if endpoint == "issues" and "pull_request" in data:
                        endpoint = "pulls"
                    records[("PR" if endpoint == "pulls" else "Issue", int(number))].append(
                        (data, source)
                    )
        for key, choices in records.items():
            if key[0] == "PR":
                choices.sort(key=lambda entry: "/pulls/" not in entry[1]["url"])
        return records

    @cached_property
    def _release_pages(self):
        url = f"https://api.github.com/repos/{self.repo}/releases"
        return sorted(
            (s for s in self._sources(url_prefixes=[url]) if s["kind"] == "api_response"
             and s["url"].split("?")[0] == url), key=lambda source: source["source_id"],
        )

    @cached_property
    def _releases(self):
        rows = {}
        for source in self._release_pages:
            for data, start, end in _array_objects(source["text"]):
                if isinstance(data.get("tag_name"), str):
                    rows.setdefault(data["tag_name"], (data, source, start, end))
        return rows

    @cached_property
    def _discussion(self):
        by_number = defaultdict(list)
        for source in self._sources(kinds=DISCUSSION_KINDS):
            mapping = discussion_mapping(source)
            match = re.match(r"https://github\.com/[^/]+/[^/]+/(pull|issues)/(\d+)(?:[?#]|$)",
                             source["url"])
            if mapping:
                number = int(mapping["number"])
            elif match:
                number = int(match[2])
            else:
                continue
            by_number[number].append(source)
        return by_number

    def _status(self, key):
        records = self._thread_details(key)
        if not records:
            return {}
        data, source = records[0]
        return {"title": data.get("title"), "source_id": source["source_id"],
                **{key: data[key] for key in STATUS_FIELDS if key in data}}

    def _status_passages(self, key):
        records = self._thread_details(key)
        if not records:
            return []
        _, source = records[0]
        fields = [(field, start, end) for field, _, start, end in _fields(source)
                  if field in {"number", *STATUS_FIELDS}]
        role = "official_pr_status" if key[0] == "PR" else "official_issue_status"
        groups = []
        for field, start, end in fields:
            if groups and start - groups[-1][1] <= 64 and end - groups[-1][0] <= 520:
                groups[-1][1] = end
                groups[-1][2].append(field)
            else:
                groups.append([start, end, [field]])
        return [self._passage(source, start, end, evidence_role=role, fields=names)
                for start, end, names in groups]

    def _thread_details(self, key):
        return self._thread_records.get(key, [])

    def _canonical_thread(self, key):
        prefix, number = key
        other = ("PR" if prefix == "Issue" else "Issue", number)
        posts = self._discussion.get(number, [])

        def exists(candidate):
            body_kind = "pr_body" if candidate[0] == "PR" else "issue_body"
            return candidate in self._thread_records or any(s["kind"] == body_kind for s in posts)

        # The issues endpoint also serves pull requests. Prefer the official PR type.
        if ("PR", number) in self._thread_records:
            return "PR", number
        if not exists(key) and exists(other):
            return other
        return key

    def _thread_resolution(self, requested, resolved):
        if requested == resolved:
            return {}
        ref = f"{resolved[0]}#{resolved[1]}"
        return {"resolved_ref": ref, "resolution_note":
                f"#{resolved[1]} 在冻结库中的实体类型为 {THREAD_KINDS[resolved[0]]}（{ref}）。"}

    def _posts(self, key):
        prefix, number = key
        allowed_body = "pr_body" if prefix == "PR" else "issue_body"
        posts = [s for s in self._discussion.get(number, [])
                 if s["kind"] == allowed_body or s["kind"] not in {"pr_body", "issue_body"}]
        return sorted(posts, key=lambda s: (s["kind"] != allowed_body,
                                            instant(s["occurred_at"]) is None,
                                            instant(s["occurred_at"]), s["source_id"]))

    def _discussion_inventory(self, key):
        counts = dict.fromkeys(DISCUSSION_COUNT_KEYS.values(), 0)
        for post in self._posts(key):
            counts[DISCUSSION_COUNT_KEYS[post["kind"]]] += 1
        return {"frozen_discussion_counts": counts, "discussion_note": DISCUSSION_NOTE}

    def _release_passages(self, entity):
        release = self._releases.get(entity["properties"].get("tag"))
        if not release:
            return []
        _, source, start, _ = release
        return [self._passage(source, left, right, evidence_role="official_release")
                for key, _, left, right in _fields(source, start) if key in RELEASE_FIELDS]

    def _entities(self, *, ids=None, types=None, numbers=None, tags=None, paths=None):
        if not isinstance(self.graph, dict):
            return self.graph.fetch_entities(
                self.dataset_id, ids=ids, types=types, numbers=numbers, tags=tags, paths=paths,
            )
        return [e for e in self.graph["entities"]
                if (ids is None or e["id"] in ids) and (types is None or e["type"] in types)
                and (numbers is None or e["properties"].get("number") in numbers)
                and (tags is None or e["properties"].get("tag") in tags)
                and (paths is None or e["properties"].get("path") in paths)]

    def _relations(self, *, ids=None, types=None, to_ids=None):
        if not isinstance(self.graph, dict):
            return self.graph.fetch_relations(self.dataset_id, ids=ids, types=types, to_ids=to_ids)
        return [r for r in self.graph["relations"] if (ids is None or r["id"] in ids)
                and (types is None or r["type"] in types)
                and (to_ids is None or r["to_id"] in to_ids)]

    def _search_entities(self, terms, kinds, limit, statuses=()):
        if not kinds:
            return []
        if isinstance(self.graph, dict):
            entities = self._entities(types=kinds)
        else:
            entities = self.graph.search_agent_entities(
                self.dataset_id, sorted(terms), kinds, list(statuses), max(100, limit * 12),
            )
        scored = []
        for entity in entities:
            if statuses and entity["properties"].get("status") not in statuses:
                continue
            text = _properties_text(entity)
            hits = sum(_matches(term, text) for term in terms)
            if hits or not terms:
                scored.append((hits, entity))
        return sorted(scored, key=lambda pair: (-pair[0], pair[1]["id"]))[:limit]

    def _summary(self, entity):
        props = entity["properties"]
        kind = entity["type"]
        row = {"ref": _ref(entity), "entity_id": entity["id"], "kind": kind, "entity_type": kind}
        if key := _thread_ref(row["ref"]):
            row.update({k: props[k] for k in ("title", *STATUS_FIELDS) if k in props})
            row.update(self._status(key))
        elif entity["type"] == "Release" and props.get("tag") in self._releases:
            data, source, *_ = self._releases[props["tag"]]
            row.update({key: data.get(key) for key in RELEASE_FIELDS})
            row["source_id"] = source["source_id"]
        else:
            row.update({k: props[k] for k in ("title", "statement", "subject", "action", "status",
                                             "path", "qualified_name", "tag", "sha") if k in props})
        return row

    @validate_call(config=ConfigDict(strict=True))
    def search_graph(self, queries: list[str], kinds: list[str] | None = None, limit: int = 12):
        if not 1 <= len(queries) <= 20 or not 1 <= limit <= 50:
            raise ValueError("需要 1–20 组检索词，limit 需在 1–50 之间")
        groups = [_terms(query, self.repo) for query in queries]
        terms = set().union(*groups)
        permitted = set(ENTITY_TYPES if kinds is None else map(_kind, kinds))
        exact_threads = {self._canonical_thread(key) for q in queries if (key := _thread_ref(q.strip()))}
        identifiers = {
            word.casefold() for query in queries
            for word in re.findall(r"[A-Za-z_][A-Za-z0-9_./:-]*", query)
            if re.search(r"[._/]|[a-z][A-Z]", word)
        }
        weights = {}
        fts = lexical_candidate_sources(self.scoped_url, terms, force_index=True, term_weights=weights)
        candidates = {}

        def propose(row, relevance, preview="", hit_source_id=None):
            if relevance <= 0:
                return
            ref = row["ref"]
            if ref not in candidates or relevance > candidates[ref][0]:
                view = {**row, "entity_type": row["kind"], "preview": preview[:260]}
                if hit_source_id:
                    view["hit_source_id"] = hit_source_id
                candidates[ref] = (relevance, view)
            if row.get("entity_id"):
                candidates[ref][1].setdefault("entity_id", row["entity_id"])

        def score(text):
            lower = text.casefold()
            hits = {term for term in terms if _matches(term, lower)}
            if not hits:
                return 0.0
            weighted = {term: weights.get(term, 1.5) *
                        (2.4 if term in identifiers else 1) for term in hits}
            best = max((sum(weighted[t] for t in group & hits) * (1 + 0.25 * (len(group & hits) - 1))
                        for group in groups), default=0)
            return best + 0.15 * sum(weighted.values())

        def thread_candidate(key, title, body, source_id):
            key = self._canonical_thread(key)
            kind = THREAD_KINDS[key[0]]
            if kind not in permitted:
                return
            official = self._status(key)
            title = official.get("title") or title
            relevance = 2 * score(title) + 0.85 * score(body)
            if key in exact_threads:
                relevance += 1000
            lower = body.casefold()
            positions = [lower.find(term) for term in terms if term in lower]
            preview_start = max(0, min(positions) - 55) if positions else 0
            propose({"ref": f"{key[0]}#{key[1]}", "kind": kind, "title": title, **official},
                    relevance, body[preview_start:preview_start + 260], source_id)

        # Title lookup is independent of long records and FTS candidate volume in both arms.
        for key, records in self._thread_records.items():
            data, source = records[0]
            thread_candidate(key, data.get("title") or "", "", source["source_id"])
        for number, sources in self._discussion.items():
            for source in sources:
                if source["kind"] in {"pr_body", "issue_body"}:
                    prefix = "PR" if source["kind"] == "pr_body" else "Issue"
                    thread_candidate((prefix, number), source.get("title") or "", "", source["source_id"])

        for source in fts:
            mapping = discussion_mapping(source)
            title = source.get("title") or ""
            match = re.search(r"/(pulls?|issues)/(\d+)(?:[?#]|$)", source["url"])
            mapped_number = (mapping or {}).get("number")
            if match or mapped_number is not None:
                number = int(mapped_number if mapped_number is not None else match[2])
                is_pr = (match and match[1] in {"pull", "pulls"}) or source["kind"] == "pr_body"
                key = ("PR" if is_pr else "Issue", number)
                body = source["text"]
                if source["kind"] == "api_response":
                    # Score the human discussion, not the repeated URLs, counts and API keys.
                    data = next((data for data, record in self._thread_details(self._canonical_thread(key))
                                 if record["source_id"] == source["source_id"]), {})
                    body = data.get("body") or ""
                thread_candidate(key, title, body, source["source_id"])
            elif kinds is None and source["kind"] not in {"git_output", "api_response"}:
                lower = source["text"].casefold()
                positions = [lower.find(term) for term in terms if term in lower]
                if positions:
                    preview_start = max(0, min(positions) - 55)
                    propose({"ref": f"Source:{source['source_id']}", "kind": source["kind"], "title": title},
                            0.65 * score(source["text"]) + score(title),
                            source["text"][preview_start:preview_start + 260], source["source_id"])

        def ranked():
            return sorted(candidates.values(), key=lambda entry: (-entry[0], entry[1]["ref"]))

        if self.ablation_mode == "kg_agent":
            graph_kinds = sorted(permitted & set(ENTITY_TYPES) - {"PullRequest", "Issue"}) if terms else []
            for kind in graph_kinds:
                for _, entity in self._search_entities(terms, [kind], min(limit * 4, 120)):
                    props = entity["properties"]
                    row = self._summary(entity)
                    relevance = (score(_properties_text(entity)) +
                                 score(str(props.get("title") or "")))
                    if any(str(props.get(field, "")).casefold() in terms
                           for field in ("qualified_name", "path", "sha", "tag")):
                        relevance *= 2
                    propose(row, relevance, str(props.get("statement") or props.get("title") or row["ref"]))
            initial = ranked()[:limit]
            high_seeds = {row["ref"] for _, row in initial[:4]}
            numbers = sorted({key[1] for _, row in initial if (key := _thread_ref(row["ref"]))})
            if numbers:
                for entity in self._entities(types=["PullRequest", "Issue"], numbers=numbers):
                    if _ref(entity) in candidates:
                        candidates[_ref(entity)][1]["entity_id"] = entity["id"]
            selected = {row["entity_id"]: (relevance, row) for relevance, row in initial
                        if row.get("entity_id")}
            for summary in self._neighbors(list(selected)):
                relevance, seed = selected[summary["id"]]
                graph_summary = {"links": [], "decision_count": summary["decision_count"]}
                if seed["kind"] == "PullRequest":
                    graph_summary.update(has_merge_edge=summary["merged"],
                                         changed_file_count=summary["changed_file_count"])
                seed["graph_summary"] = graph_summary
                decisions = []
                for link in summary["links"]:
                    entity = link["entity"]
                    neighbor = self._summary(entity)
                    ref = neighbor["ref"]
                    graph_summary["links"].append({"ref": ref, "types": link["types"]})
                    if entity["type"] == "Decision":
                        statement = str(neighbor.get("statement", ""))[:160]
                        decisions.append({"ref": ref, "statement": statement, "status": neighbor.get("status")})
                    if entity["type"] not in permitted or seed["ref"] not in high_seeds:
                        continue
                    weight = 0.8 if "Closes" in link["types"] else 0.72
                    prior = candidates.get(ref)
                    if prior:
                        score_before, row = prior
                        candidates[ref] = (max(score_before, min(relevance, 60) * weight), row)
                    else:
                        propose(neighbor, min(relevance, 60) * weight)
                    row = candidates[ref][1]
                    if row is not seed:
                        row.setdefault("linked_from", []).append(
                            {"ref": seed["ref"], "types": link["types"]})
                if decisions:
                    seed["decisions"] = decisions[:2]
        rows = [row for _, row in ranked()[:limit]]
        return {"items": rows, "entity_count": sum(row["kind"] in ENTITY_TYPES for row in rows)}

    def _neighbors(self, selected):
        if not selected:
            return []
        if not isinstance(self.graph, dict):
            return self.graph.agent_neighbors(self.dataset_id, selected)
        entities = {e["id"]: e for e in self.graph["entities"]}
        adjacency = defaultdict(lambda: defaultdict(set))
        merged, touched = defaultdict(set), defaultdict(set)
        for edge in self.graph["relations"]:
            left, right, kind = edge["from_id"], edge["to_id"], edge["type"]
            if kind in NAVIGATION_EDGES:
                adjacency[left][right].add(kind)
                adjacency[right][left].add(kind)
            elif kind == "MergedAs":
                merged[left].add(right)
            elif kind == "Touches":
                touched[left].add(entities[right]["properties"].get("path"))
        return [{
            "id": seed, "merged": bool(merged[seed]),
            "changed_file_count": len(set().union(*(touched[c] for c in merged[seed])) - {None}),
            "decision_count": sum(entities[n]["type"] == "Decision" for n in adjacency[seed]),
            "links": [{"entity": entities[n], "types": sorted(adjacency[seed][n])}
                      for n in sorted(adjacency[seed], key=lambda n: (entities[n]["type"] == "Decision", n))[:8]],
        } for seed in selected]

    def _resolve(self, ref):
        if key := _thread_ref(ref):
            resolved = self._canonical_thread(key)
            entities = self._entities(types=["Issue", "PullRequest"], numbers=[resolved[1]])
            expected = [e for e in entities if e["type"] == THREAD_KINDS[resolved[0]]]
            return expected or (entities if not self._thread_details(resolved) else [])
        if entities := self._entities(ids=[ref]):
            return entities
        kind, _, value = ref.partition(":")
        kind = _kind(kind)
        if kind == "Release":
            return self._entities(types=[kind], tags=[value])
        if kind == "File":
            path, revision = _file_ref(value)
            revision = revision or self.frozen_head
            return [e for e in self._entities(types=[kind], paths=[path])
                    if revision and (e["properties"].get("commit_sha") or "").startswith(revision)]
        if kind not in {"Commit", "Function"} or not value:
            return []
        if kind == "Commit" and not re.fullmatch(r"[0-9a-fA-F]{7,40}", value):
            return []
        entities = (self._entities(types=[kind]) if isinstance(self.graph, dict)
                    else self.graph.resolve_agent_entities(self.dataset_id, kind, value.casefold()))
        if kind == "Commit":
            return [e for e in entities if (e["properties"].get("sha") or "").startswith(value.lower())]
        return [e for e in entities if value.casefold() in {
            str(e["properties"].get("name")).casefold(),
            str(e["properties"].get("qualified_name")).casefold(),
        }]

    def _path_page(self, seed, depth, offset, limit, edge_types=()):
        seed_id = seed["id"]
        if not isinstance(self.graph, dict):
            return self.graph.agent_paths(self.dataset_id, seed_id, depth, offset, limit, edge_types)
        adjacent = defaultdict(list)
        for edge in self.graph["relations"]:
            if not edge_types or edge["type"] in edge_types:
                adjacent[edge["from_id"]].append((edge["id"], edge["to_id"]))
                adjacent[edge["to_id"]].append((edge["id"], edge["from_id"]))
        hubs = {e["id"] for e in self.graph["entities"]
                if e["type"] in {"Release", "Project", "Developer"}}
        paths = []
        for rid, neighbor in adjacent[seed_id]:
            paths.append({"entity_ids": [seed_id, neighbor], "relation_ids": [rid]})
            if depth == 2 and neighbor not in hubs:
                paths.extend({"entity_ids": [seed_id, neighbor, end], "relation_ids": [rid, rid2]}
                             for rid2, end in adjacent[neighbor] if end not in {seed_id, neighbor})
        return sorted(paths, key=lambda path: (len(path["relation_ids"]), path["relation_ids"],
                                               path["entity_ids"]))[offset:offset + limit]

    def _reachable_count(self, entity):
        seed = entity["id"]
        if isinstance(self.graph, dict):
            return len({r["from_id"] for r in self._relations(types=["ReachableIn"], to_ids=[seed])})
        return self.graph.agent_reachable_count(self.dataset_id, seed)

    def _related(self, entity):
        ref = _ref(entity)
        key = _thread_ref(ref)
        if not key:
            return []
        reasons = defaultdict(set)
        if isinstance(self.graph, dict):
            close_edges = self._relations(types=["Closes", "ClaimsToClose"])
            issue_ids = ({entity["id"]} if key[0] == "Issue" else
                         {r["to_id"] for r in close_edges if r["from_id"] == entity["id"]})
            nearby = {r["from_id"] for r in close_edges if r["to_id"] in issue_ids}
            by_id = {e["id"]: e for e in self.graph["entities"]}
            prs = self._relations(types=["MergedAs"])
            commits = {r["to_id"] for r in prs if r["from_id"] == entity["id"]}
            touches = self._relations(types=["Touches"])

            def path_of(edge):
                return by_id[edge["to_id"]]["properties"].get("path")

            paths = {path_of(r) for r in touches if r["from_id"] in commits} - {None}
            same_files = {r["from_id"] for r in touches if path_of(r) in paths}
            for peer in nearby:
                reasons[_ref(by_id[peer])].add("shared_issue")
            for row in prs:
                if row["to_id"] in same_files:
                    reasons[_ref(by_id[row["from_id"]])].add("shared_changed_file")
        else:
            for candidate in self.graph.related_agent_prs(self.dataset_id, entity["id"]):
                reasons[_ref(candidate["entity"])].add(candidate["reason"])

        title = self._status(key).get("title") or entity["properties"].get("title") or ""
        original = tokens(title, repo=self.repo) - TOPIC_NOISE
        for peer, records in self._thread_records.items():
            if peer[0] != "PR" or peer == key:
                continue
            candidate_title = records[0][0].get("title") or ""
            other = tokens(candidate_title, repo=self.repo) - TOPIC_NOISE
            if original and (original == other or len(original & other) >= 2
                             and len(original & other) / len(original | other) >= 0.55):
                reasons[f"PR#{peer[1]}"].add("similar_title")
        reasons.pop(ref, None)
        rows = []
        for peer, links in sorted(reasons.items(), key=lambda item: (
            "shared_issue" not in item[1], "similar_title" not in item[1], -len(item[1]), item[0],
        ))[:6]:
            peer_key = _thread_ref(peer)
            rows.append({"ref": peer, "entity_type": THREAD_KINDS[peer_key[0]],
                         "related_to": ref, "reasons": sorted(links),
                         **self._status(peer_key), "passages": self._status_passages(peer_key)})
        return rows

    def _edge_view(self, edge, path_entities):
        origin, target = path_entities[edge["from_id"]], path_entities[edge["to_id"]]
        level = EDGE_SOURCES[edge["type"]]
        if (edge["type"] == "HasRelease" and target["properties"].get("origin") == "tag"
                and target["properties"].get("tag") not in self._releases):
            level = "Git实证（仅标签）"
        return {"type": edge["type"], "evidence_level": level,
                "from": _ref(origin), "to": _ref(target)}

    def _edge_passages(self, edge, nodes, sources):
        kind = edge["type"]
        left, right = nodes.get(edge["from_id"]), nodes.get(edge["to_id"])
        if kind == "MergedAs":
            return self._status_passages(_thread_ref(_ref(left)))
        if kind == "HasRelease" and _ref(right).removeprefix("Release:") in self._releases:
            return self._release_passages(right)
        passages = []
        for eid in edge["evidence_ids"]:
            evidence = self.path_evidence.get(eid)
            if not evidence:
                continue
            source = sources[evidence["source_id"]]
            start, end = evidence["start"], evidence["end"]
            endpoint = (source.get("api_metadata") or {}).get("endpoint", source["url"])
            if kind == "Closes" and endpoint == "https://api.github.com/graphql":
                for data, lo, hi in _array_objects(evidence["quote"]):
                    if graphql_issue_closed_by(data, self.repo, right["properties"]["number"],
                                               left["properties"]["number"]):
                        passages.append(self._passage(source, start + lo, start + hi,
                                                      evidence_role="official_graphql_closes"))
                continue
            role = {"Closes": "official_api_closes", "ClaimsToClose": "text_claims_to_close",
                    "MentionsPR": "release_mentions_pr"}.get(kind, kind)
            # Most edge proofs are short. Larger captures stay available by source ID.
            passages.append(self._passage(source, start, min(start + 1100, end), evidence_role=role))
        return passages

    @validate_call(config=ConfigDict(strict=True))
    def inspect_graph_entity(self, entity_refs: list[str], depth: int = 2, offset: int = 0):
        if self.ablation_mode != "kg_agent":
            raise ValueError("当前模式无图谱检查工具")
        if not 1 <= len(entity_refs) <= 6 or depth not in {1, 2} or offset < 0:
            raise ValueError("需要 1–6 个引用、depth 为 1 或 2、offset 非负")
        subjects, items, page_offsets = {}, [], {}
        resolutions = {}
        for ref in entity_refs:
            entities = self._resolve(ref)
            key = _thread_ref(ref)
            is_file = ref.casefold().startswith("file:")
            if key:
                resolved = self._canonical_thread(key)
                if len(entities) == 1:
                    resolved = _thread_ref(_ref(entities[0]))
                resolution = self._thread_resolution(key, resolved)
            elif is_file:
                value = ref.partition(":")[2]
                path, revision = _file_ref(value)
                selected = entities[0]["properties"].get("commit_sha") if len(entities) == 1 else None
                resolution = self._file_resolution(path, revision, selected)
            else:
                resolution = {}
            if not entities:
                row = {"ref": ref, "status": "unresolved", **resolution}
                if key and (self._thread_details(resolved) or self._posts(resolved)):
                    row.update(status="frozen_source_only", entity_type=THREAD_KINDS[resolved[0]],
                               **self._status(resolved), **self._discussion_inventory(resolved),
                               passages=self._status_passages(resolved))
                elif is_file:
                    spans, info = self._file_target(value)
                    row.update(info)
                    if spans:
                        row.update(status="frozen_source_only", entity_type="File",
                                   source_id=spans[0][0]["source_id"])
                items.append(row)
            elif len(entities) > 6 or (is_file and len(entities) > 1):
                items.append({"ref": ref, "status": "ambiguous", "count": len(entities),
                              "candidates": [self._summary(e) for e in entities[:6]], **resolution})
            else:
                subjects.update((e["id"], e) for e in entities)
                if resolution:
                    resolutions.update((e["id"], resolution) for e in entities)
        for entity in subjects.values():
            row = self._summary(entity)
            key = _thread_ref(row["ref"])
            row.update(resolutions.get(entity["id"], {}), properties=entity["properties"])
            if entity["type"] == "Release":
                row.update(reachable_commit_count=self._reachable_count(entity),
                           navigation_note="核对具体提交是否包含于某版本请用 check_git_evidence。",
                           passages=self._release_passages(entity))
            elif key:
                row.update(self._discussion_inventory(key), passages=self._status_passages(key))
            items.append(row)
        entity_items, path_items, supporting_items = items, [], []
        key_items = []
        per_entity_paths = []
        for entity in subjects.values():
            limit = min(16, max(4, 30 // len(subjects)))
            kind = entity["type"]
            edge_types = (("HasRelease", "MentionsPR") if kind == "Release"
                          else ("HasRelease", "ABOUT") if kind == "Project" else ())
            paths = self._path_page(entity, 1 if edge_types else depth, offset, limit + 1, edge_types)
            representative = (self._path_page(entity, 1, 0, 5, ("ReachableIn",))
                              if kind == "Release" and offset == 0 else [])
            per_entity_paths.append([*paths[:limit], *representative])
            if len(paths) > limit:
                page_offsets[entity["id"]] = offset + limit
        graph_paths = [paths[i] for i in range(max(map(len, per_entity_paths), default=0))
                       for paths in per_entity_paths if i < len(paths)]
        relation_ids = sorted({rid for path in graph_paths for rid in path["relation_ids"]})
        relations = {edge["id"]: edge for edge in self._relations(ids=relation_ids)} if relation_ids else {}
        node_ids = sorted({eid for path in graph_paths for eid in path["entity_ids"]} - subjects.keys())
        nodes = {**subjects, **{e["id"]: e for e in self._entities(ids=node_ids)}} if node_ids else subjects
        evidence_ids = sorted({eid for edge in relations.values() for eid in edge["evidence_ids"]})
        evidence = (
            [item for item in self.graph["evidence"] if item["evidence_id"] in evidence_ids]
            if isinstance(self.graph, dict) else self.graph.fetch_evidence(self.dataset_id, evidence_ids)
        ) if evidence_ids else []
        source_ids = sorted({e["source_id"] for e in evidence} | (set(node_ids) - nodes.keys()))
        sources = {s["source_id"]: s for s in self._sources(ids=source_ids)} if source_ids else {}
        for item in evidence:
            source = sources.get(item["source_id"])
            if (source and 0 <= item["start"] < item["end"] <= len(source["text"])
                    and source["text"][item["start"]:item["end"]] == item["quote"]):
                eid = item["evidence_id"]
                self.path_evidence[eid] = {**item, "url": source["url"], "author": source["author"],
                                           "time": source["occurred_at"], "text_sha256": source["text_sha256"]}
        related_items = []
        for entity in subjects.values():
            related_items.extend(self._related(entity))

        # Register the path geometry, with evidence and neighbor API rows deduplicated across paths.
        seen_paths, shown_edges, shown_api = set(), set(), set(subjects)
        cited = {p["passage_id"] for row in entity_items for p in row.get("passages", [])}
        for path in graph_paths:
            relation_ids = tuple(path["relation_ids"])
            key = min(relation_ids, relation_ids[::-1])
            if key in seen_paths:
                continue
            seen_paths.add(key)
            edges = [relations[rid] for rid in relation_ids]
            eids = sorted({eid for edge in edges for eid in edge["evidence_ids"]
                           if eid in self.path_evidence})
            entities = [nodes[identity] if identity in nodes else {
                "id": identity, "dataset_id": self.dataset_id, "type": "SourceDocument",
                "properties": {"title": sources.get(identity, {}).get("title") or "原文",
                               "url": sources.get(identity, {}).get("url", "")},
            } for identity in path["entity_ids"]]
            self.paths[key] = {**path, "relations": edges, "entities": entities, "evidence_ids": eids}
            path_entities = {entity["id"]: entity for entity in entities}
            path_items.append({
                "path_key": list(key), "nodes": [_ref(e) for e in entities],
                "edges": [self._edge_view(edge, path_entities) for edge in edges],
                "evidence_ids": eids,
            })
            for edge in edges:
                if edge["id"] in shown_edges:
                    continue
                shown_edges.add(edge["id"])
                view = self._edge_view(edge, path_entities)
                target_items = (key_items if view["type"] in {"Closes", "ClaimsToClose", "MergedAs"}
                                else supporting_items)
                if view["type"] == "ReachableIn":
                    continue
                for p in self._edge_passages(edge, nodes, sources):
                    if p["passage_id"] in cited:
                        continue
                    target_items.append({"relation": view, "passage": p})
                    cited.add(p["passage_id"])
            for entity in entities:
                if entity["id"] in shown_api:
                    continue
                shown_api.add(entity["id"])
                key_thread = _thread_ref(_ref(entity))
                if key_thread:
                    supporting_items.append({**self._summary(entity),
                                             **self._discussion_inventory(key_thread),
                                             "passages": [p for p in self._status_passages(key_thread)
                                                          if p["passage_id"] not in cited]})
                elif entity["type"] == "Release" and entity["properties"].get("tag") in self._releases:
                    supporting_items.append({**self._summary(entity),
                                             "passages": self._release_passages(entity)})
        # Keep key paths, related comparison and some underlying evidence in the first page.
        key_items.sort(key=lambda r: r["relation"]["type"] != "Closes")
        return {"items": [*entity_items, *key_items, *path_items[:8], *related_items[:6],
                          *supporting_items[:12], *path_items[8:], *related_items[6:],
                          *supporting_items[12:]],
                "entity_count": len(nodes), "path_count": len(seen_paths),
                "next_path_offsets": page_offsets}

    @cached_property
    def _file_sources(self):
        snapshots = defaultdict(dict)
        for source in self._sources(kinds=["code"]):
            origin, _, key = source["origin_key"].partition(":")
            sha, _, path = key.partition(":")
            if origin == "code" and SHA.fullmatch(sha) and path:
                snapshots[path][sha] = source
        for (sha, check), source in self.receipts.items():
            if check.startswith("file_snapshot:"):
                snapshots[check.partition(":")[2]][sha] = source
        return snapshots

    def _file_resolution(self, path, revision, selected=None):
        snapshots = self._file_sources.get(path, {})
        shas = set(snapshots)
        if self.ablation_mode == "kg_agent":
            shas.update(e["properties"].get("commit_sha") for e in
                        self._entities(types=["File"], paths=[path]))
        info = {"historical_snapshot_refs": [f"File:{path}@{sha}" for sha in sorted(
            sha for sha in shas if sha and sha != self.frozen_head)]}
        if selected and selected in shas:
            info["resolved_ref"] = f"File:{path}@{selected}"
            if revision is None:
                info["resolution_note"] = "未指定修订，已使用冻结默认分支快照。"
        return info

    def _file_target(self, value):
        path, revision = _file_ref(value)
        prefix = revision or self.frozen_head
        sources = self._file_sources.get(path, {})
        matching = [sha for sha in sources if prefix and sha.startswith(prefix)]
        sha = matching[0] if len(matching) == 1 else None
        spans = [(sources[sha], 0, len(sources[sha]["text"]))] if sha else []
        return spans, self._file_resolution(path, revision, sha)

    def _read_target(self, target):
        kind, _, value = target.partition(":")
        if kind.casefold() == "release" and value in self._releases:
            _, source, start, end = self._releases[value]
            return [(source, start, end)]
        if kind.casefold() == "source":
            bundle = self._receipts_by_id.get(value)
            sources = [bundle] if bundle else self._sources(ids=[value])
            return [(s, 0, len(s["text"])) for s in sources]
        return []

    def _read_spans(self, target, spans, limit, offset, *, line_numbers=False, **labels):
        items, position, remaining = [], 0, limit
        for source, span_start, span_end in spans:
            size = span_end - span_start
            if size == 0 and offset == position and remaining:
                items.append({"target": target, "source_id": source["source_id"], "empty_source": True})
            start = span_start + max(0, offset - position)
            stop = min(span_end, start + remaining)
            while start < stop:
                end = min(stop, start + 2800)
                if end < stop and (boundary := source["text"].rfind("\n", start, end)) > start:
                    end = boundary + 1
                metadata = ({"start_line": source["text"].count("\n", 0, start) + 1,
                             "end_line": source["text"].count("\n", 0, end - 1) + 1}
                            if line_numbers else {})
                items.append({"target": target, "passage":
                              self._passage(source, start, end, **metadata, **labels)})
                remaining -= end - start
                start = end
            position += size
        if not spans:
            items.append({"target": target, "status": "unavailable_in_frozen_sources"})
        used = limit - remaining
        return items, (offset + used if offset + used < position else None)

    @validate_call(config=ConfigDict(strict=True))
    def read_source(self, targets: list[str], max_chars_per_target: int = 16000, offset: int = 0):
        if not 1 <= len(targets) <= 12 or offset < 0 or not 1 <= max_chars_per_target <= 100_000:
            raise ValueError("需要 1–12 个目标、非负 offset 和 1–100000 字符的每目标页长")
        items, next_offsets = [], {}
        for target in targets:
            info = {}
            is_file = target.casefold().startswith("file:")
            if requested := _thread_ref(target):
                key = self._canonical_thread(requested)
                posts = self._posts(key)
                metadata = [source for _, source in self._thread_details(key)]
                spans = [(s, 0, len(s["text"])) for s in [*posts, *metadata]]
                items.append({"target": target, "ref": f"{key[0]}#{key[1]}",
                              "entity_type": THREAD_KINDS[key[0]], **self._discussion_inventory(key),
                              **self._thread_resolution(requested, key),
                              "passages": self._status_passages(key)})
            elif is_file:
                spans, info = self._file_target(target.partition(":")[2])
            else:
                spans = self._read_target(target)
            rows, next_offset = self._read_spans(target, spans, max_chars_per_target, offset,
                                                 line_numbers=is_file)
            if rows:
                rows[0].update(info)
            items.extend(rows)
            if next_offset is not None:
                next_offsets[target] = next_offset
        return {"items": items, "next_offsets": next_offsets}

    @cached_property
    def _git_index(self):
        return _index_git_ancestry(self._sources(kinds=["git_output"]))

    def _formal_releases(self):
        return sorted((data for data, *_ in self._releases.values()
                       if data.get("prerelease") is False and data.get("draft") is False
                       and instant(data.get("published_at"))),
                      key=lambda row: (instant(row["published_at"]), row["tag_name"]))

    def _commit_sha(self, target):
        if not re.fullmatch(r"(?i)Commit:[0-9a-f]{7,40}", target):
            return None
        prefix = target.partition(":")[2].lower()
        if len(prefix) == 40:
            return prefix
        if self.ablation_mode == "kg_agent":
            graph_shas = {e["properties"]["sha"] for e in self._resolve(target)}
        else:
            graph_shas = set()
        _, walks, parents = self._git_index
        matches = graph_shas | {sha for sha in {*parents, *walks, *(s for s, _ in self.receipts)}
                                if sha.startswith(prefix)}
        return next(iter(matches)) if len(matches) == 1 else None

    @validate_call(config=ConfigDict(strict=True))
    def check_git_evidence(self, targets: list[str], include_patch: bool = True,
                           max_patch_chars: int = 20000, offset: int = 0):
        if not 1 <= len(targets) <= 12 or offset < 0 or not 1 <= max_patch_chars <= 100_000:
            raise ValueError("需要 1–12 个目标、非负 offset 和 1–100000 字符的补丁页长")
        items, next_offsets = [], {}
        for target in targets:
            requested = _thread_ref(target)
            key = self._canonical_thread(requested) if requested else None
            resolution = self._thread_resolution(requested, key) if key else {}
            if key and key[0] == "PR":
                official = self._status(key)
                sha = official.get("merge_commit_sha")
                items.append({"target": target, "official": official, **resolution,
                              "passages": self._status_passages(key)})
                if official.get("merged") is not True:
                    items.append({"target": target, "status": "not_merged" if
                                  official.get("merged") is False else "merge_not_confirmed"})
                    continue
                if not isinstance(sha, str) or not SHA.fullmatch(sha):
                    sha = None
            elif key:
                items.append({"target": target, "status": ("issue_has_no_merge_commit"
                              if self._thread_details(key) or self._posts(key) else "unresolved_thread"),
                              **resolution, "passages": self._status_passages(key)})
                continue
            elif target.casefold().startswith("file:"):
                spans, info = self._file_target(target.partition(":")[2])
                if spans:
                    rows, _ = self._read_spans(target, spans, max_patch_chars, offset, line_numbers=True)
                    items.extend({**row, **info} for row in rows[:1])
                    items.extend(rows[1:])
                    if offset + max_patch_chars < spans[0][2]:
                        next_offsets[target] = offset + max_patch_chars
                else:
                    items.append({"target": target, "status": "unavailable_in_frozen_sources", **info})
                continue
            else:
                sha = self._commit_sha(target)
            if not sha:
                items.append({"target": target, "status": "unresolved_commit"})
                continue
            releases = self._formal_releases()
            membership = self.receipts.get((sha, "release_membership"))
            checks = release_checks(membership, sha) if membership else []
            portable_tags = [(row["tag_name"], row["published_at"]) for row in checks]
            formal_tags = [(row["tag_name"], row["published_at"]) for row in releases]
            other_checks = []
            portable = membership is not None and portable_tags == formal_tags
            if portable:
                other_checks = other_tag_checks(membership, sha)
            else:
                checks = []
                for release in releases:
                    record = _ancestry_record(self._git_index, release, sha)
                    state = record[0] if record else None
                    checks.append({"tag_name": release["tag_name"],
                                   "published_at": release["published_at"], "contains": state})
                    if record:
                        span = record[1]
                        walk = self._git_index[1][self._git_index[0][release["tag_name"]]]
                        start, end = (span["start"], span["end"]) if state is True else (
                            0, len(walk["text"]),
                        )
                        rows, _ = self._read_spans(target, [(walk, start, end)], end - start, 0)
                        items.extend(rows)
            earliest = next((i for i, row in enumerate(checks) if row["contains"] is True), None)
            proved_earliest = earliest is not None and all(row["contains"] is False
                                                            for row in checks[:earliest])
            summary = {"target": target, "commit_sha": sha,
                       "formal_releases": len(checks),
                       "earliest_formal_release": checks[earliest]["tag_name"] if proved_earliest else None,
                       "previous_excluding_release": checks[earliest - 1]["tag_name"]
                       if proved_earliest and earliest else None,
                       "excluded_from_all_formal_releases": bool(checks)
                       and all(row["contains"] is False for row in checks)}
            # Keep verdicts ahead of long fallback walks and make each tag independently pageable.
            insertion = next((i for i, row in enumerate(items) if row.get("target") == target), len(items))
            items[insertion:insertion] = [summary, *({"target": target, "release_check": row} for row in checks)]
            membership_rows = []
            if portable:
                membership_rows, _ = self._read_spans(target, [(membership, 0, len(membership["text"]))],
                                                       len(membership["text"]), 0)
                items.extend(membership_rows[:1])
            if include_patch:
                patch = self.receipts.get((sha, "first_parent_patch"))
                if patch:
                    header_end = patch["git_metadata"].get("name_status_end", 0)
                    if header_end:
                        rows, _ = self._read_spans(target, [(patch, 0, header_end)], header_end, 0,
                                                   evidence_role="first_parent_name_status")
                        items.extend(rows)
                    items.append({"target": target, "patch_status": "truncated_at_freeze"
                                  if patch["git_metadata"].get("truncated") else "first_parent_patch",
                                  "first_parent": patch["git_metadata"].get("first_parent")})
                    rows, next_offset = self._read_spans(target, [(patch, header_end, len(patch["text"]))],
                                                         max_patch_chars, offset)
                    items.extend(rows[:1])
                    items.extend(membership_rows[1:])
                    membership_rows = []
                    items.extend(rows[1:])
                    if next_offset is not None:
                        next_offsets[target] = next_offset
                else:
                    raw = [s for s in fetch_git_diff_sources(self.scoped_url, [sha])
                           if (cmd := s.get("git_metadata", {}).get("command", []))
                           and cmd[1:2] in (["diff-tree"], ["diff"])
                           and cmd[:cmd.index("--") if "--" in cmd else len(cmd)][-1:] == [sha]
                           and s["git_metadata"].get("returncode") == 0]
                    patches = [s for s in raw if "\\ndiff --git" in s["text"]
                               or '"stdout": "diff --git' in s["text"]]
                    items.append({"target": target, "patch_status": "frozen_patch_json" if patches
                                  else "frozen_name_status_only" if raw else "frozen_patch_unavailable"})
                    raw = patches or raw
                    spans = [(s, 0, len(s["text"])) for s in raw]
                    if spans:
                        rows, next_offset = self._read_spans(target, spans, max_patch_chars, offset)
                        items.extend(rows)
                        if next_offset is not None:
                            next_offsets[target] = next_offset
            items.extend(membership_rows[1:])
            items.extend({"target": target, "other_tag_check": row} for row in other_checks)
        return {"items": items, "next_patch_offsets": next_offsets}

    @cached_property
    def _file_tree(self):
        if not self.frozen_head:
            return None
        for source in self._sources(kinds=["git_output"]):
            meta = source.get("git_metadata") or {}
            command = meta.get("command") or []
            if (command[:2] == ["git", "ls-tree"] and command[-1:] == [self.frozen_head]
                    and all(option in command for option in ("-r", "--name-only", "-z"))
                    and meta.get("returncode") == 0):
                record = json.loads(source["text"])
                stdout = record["stdout"]
                if record.get("returncode") == 0 and (not stdout or stdout.endswith("\0")):
                    return source, stdout.split("\0")[:-1]
        return None

    @validate_call(config=ConfigDict(strict=True))
    def list_project_inventory(self, scope: str, pattern: str | None = None, offset: int = 0):
        if offset < 0:
            raise ValueError("offset 必须非负")
        if pattern == "*":
            pattern = None
        if scope == "releases":
            releases = sorted(self._releases.values(), key=lambda entry: (
                entry[0].get("published_at") or entry[0].get("created_at") or "", entry[0]["tag_name"],
            ), reverse=True)
            rows = []
            for data, source, start, _ in releases:
                tags = [self._passage(source, lo, hi, evidence_role="official_release_inventory_tag")
                        for field, _, lo, hi in _fields(source, start) if field == "tag_name"]
                rows.append({"kind": "release", **{key: data.get(key) for key in RELEASE_FIELDS},
                             "body_excerpt": (data.get("body") or "")[:320],
                             "source_id": source["source_id"], "passages": tags})
            pages = []
            for page, source in enumerate(self._release_pages, 1):
                items, _ = self._read_spans("官方 /releases", [(source, 0, len(source["text"]))],
                                            len(source["text"]), 0,
                                            evidence_role="official_releases_page", frozen_page=page)
                pages.extend(items)
            return {"items": [*rows, *pages][offset:], "scope": scope, "total": len(releases),
                    "frozen_release_pages": len(self._release_pages),
                    "complete": bool(self._release_pages)}
        if scope == "files":
            if self._file_tree is None:
                return {"items": [], "scope": scope, "complete": False, "status": "missing_frozen_tree"}
            source, paths = self._file_tree
            matching = [path for path in paths if not pattern or pattern.casefold() in path.casefold()]
            items, _ = self._read_spans("冻结默认分支 git ls-tree", [(source, 0, len(source["text"]))],
                                        len(source["text"]), 0)
            return {"items": [*items, *({"path": path} for path in matching)][offset:],
                    "scope": scope, "total": len(paths), "match_count": len(matching),
                    "pattern": pattern, "commit_sha": self.frozen_head, "complete": True}
        if scope == "decisions" and self.ablation_mode == "kg_agent":
            query = (pattern or "").casefold()
            statuses = [query] if query in {"accepted", "rejected", "proposed"} else []
            terms = _terms(query, self.repo) if query and not statuses else set()
            rows = [self._summary(e) for _, e in self._search_entities(
                terms, ["Decision"], offset + 51, statuses
            )]
            return {"items": rows[offset:offset + 50], "scope": scope,
                    "next_offset": offset + 50 if len(rows) > offset + 50 else None}
        raise ValueError("当前模式无此盘点范围")
