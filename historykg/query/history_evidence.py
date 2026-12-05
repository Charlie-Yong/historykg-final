"""Select small, attributable passages for questions about a specific release or change."""

from __future__ import annotations

import ast
import json
import math
import re
from collections import Counter
from datetime import UTC, datetime
from urllib.parse import quote

from historykg.ingest.github import discussion_mapping
from historykg.io import graphql_issue_closed_by

from .frozen_git import git_receipts
from .retrieval import PATH_PATTERN, decision_terms, tokens

NUMBER = re.compile(r"(?:#\s*|\b(?:issue|pr|pull request)\s+)(\d+)(?![0-9])", re.I)
VERSION = re.compile(
    r"(?<![\w.])v?\d+(?:\.\d+)+(?:[-.]?(?:rc|a|b)\d+)?(?![a-zA-Z0-9.])", re.I | re.ASCII
)
SNAPSHOT = re.compile(
    r"(?:冻结默认分支|冻结快照|snapshot(?:\s+(?:sha|commit))?)\s*[:：=]?\s*[a-f0-9]{7,40}\b", re.I
)
RELEASE = re.compile(r"发布|发行|\brelease\b", re.I)
RELEASE_DATE = re.compile(
    r"(?:哪天|哪一天|什么时候|几号|何时)(?:正式)?(?:出|上线|发(?:出来)?)|哪天出的"
)
_NON_RELEASE_VERSION = re.compile(
    r"(?:python|py|neo4j|sqlite|postgres(?:ql)?|node(?:\.?js)?|java|jdk|pytest|"
    r"pip|tls|http|ssl|sha|unicode|utf|rfc|pep)"
    r"\s*(?:>=|<=|==|!=|[><])?\s*v?\d+(?:\.\d+)*|"
    r"(?:python|py|文档|依赖|协议|规范|接口|数据|契约|语言|环境|系统|运行时)\s*版本|"
    r"版本的\s*(?:python|py|文档|依赖|协议|规范|接口|语言|环境|系统)",
    re.I,
)
_RELEASE_VER = (
    r"(?<![\w.])v?\d+\.\d+(?:\.\d+)?(?:[-.]?(?:rc|a|b)\d+)?"
    r"(?![a-zA-Z0-9.%倍秒万元分]|ms\b|s\b|mb\b|gb\b|mib\b|gib\b)"
)
RELEASE_MEMBERSHIP = re.compile(
    r"(?:随|进入?|包含[于在]|纳入|进了|收录[于在]|收进|合[进入]|合并[到进入]|打进|发[进到]).{0,32}"
    r"(?:(?:正式|官方)?(?:\s*GitHub)?\s*(?:正式版|版本?|releases?\b)|"
    + _RELEASE_VER
    + r")|"
    r"(?:哪个|哪一?个?)(?:正式|官方)?(?:\s*GitHub)?\s*(?:正式版|版本?|releases?\b)|"
    r"(?:随|正式(?:版|(?:\s*GitHub)?\s*releases?\b)).{0,16}发布|"
    r"(?:(?:正式|官方)?(?:\s*GitHub)?\s*(?:正式版|releases?\b)|"
    + _RELEASE_VER
    + r"(?:\s*正式版)?)"
    r".{0,12}(?:(?:是否|有没有|有无)?(?:已(?:经)?)?(?:包含|收录|合[进入]|纳入)(?:了)?|"
    r"(?:里|中)(?:是否|有没有|有无)(?:已(?:经)?)?(?:包含|收录|合[进入]|纳入)?)"
    r"\s*(?:PR|Issue|#|该|这|它)|"
    r"(?:included in|first shipped in|released in|shipped in|contained in|"
    r"\bin\s+(?:(?:official|github)\s+){0,2}releases?\b|"
    r"\b(?:merged|landed)\s+into\s+(?:(?:official|github)\s+)?(?:releases?\s+)?"
    r"(?:v?\d+\.\d+|releases?\b)|"
    r"\b(?:releases?\s+(?:v?\d+\.\d+\S*\s+)?|v?\d+\.\d+(?:\.\d+)?\s+)"
    r"(?:includes?|contains?|ships?|has)\b|"
    r"\bwhich\s+(?:official\s+)?(?:github\s+)?releases?\b)",
    re.I,
)
RELEASE_IDENTITY = re.compile(
    r"(?:是|属于|算)(?:不是|否(?:为)?)?(?:一个)?(?:正式版|候选版|预发布版?)|"
    r"(?:is|was).{0,12}(?:pre[- ]?release|release candidate)",
    re.I,
)
DECISION_INTENT = re.compile(
    r"为什么|为何|决定|决策|权衡|拒绝|弃用|移除|改用|替代|"
    r"\b(?:why|decisions?|rejected?|deprecat\w*|remov\w*|replac\w*)\b", re.I,
)
TRACE = re.compile(
    r"为什么|改[动了]|修改|追溯|落实|合并|重构|变更|改过|源[码文]|测试|why|change|merge|trace|implement|diff",
    re.I,
)
CHANGE_DETAIL = re.compile(
    r"改[动了]|修改|改过|变更|什么文件|哪些文件|差异|文件列表|逐行|新增行|补丁|"
    r"实现了?什么|修复了?什么|做了?什么|干了?什么|重构了?什么|新增了?什么|添加了?什么|"
    r"移除了?什么|删除了?什么|涉及(?:什么|哪些)?(?:源码|源文件|文件|模块|测试|代码)|"
    r"源[码文]|测试文件|"
    r"\b(?:diff|files?|changed?|modif\w*|refactor\w*|touch(?:ed|es)?)\b|"
    r"\bwhat\s+(?:did|does)\b.{0,32}\b(?:do|fix|implement|add|remove|change|modify|touch)\b",
    re.I,
)
LINE_DIFF = re.compile(
    r"逐行|新增行|删除行|哪一行|哪几行|行级|补丁|\bdiff\b|"
    r"\bpatch\b|\b(?:added|removed|changed) lines?\b", re.I,
)
SHA = re.compile(r"[0-9a-f]{40}")
PYTHON_METHOD = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\.([A-Za-z_]\w*)(?![\w.])", re.ASCII)
CUTOFF = re.compile(
    r"(?:截止(?:时间)?|截至|as of|cutoff)\s*[:：]?\s*"
    r"(\d{4}-\d\d-\d\d(?:T[\d:.]+(?:Z|[+-]\d\d:\d\d))?)",
    re.I,
)
CLOSURE = re.compile(r"关闭|关掉|\bclos(?:e[sd]?|ing)\b", re.I)
STATUS_OR_CHANGE_LOOKUP = re.compile(
    r"合并|合入|合进|提交|关闭|关掉|提案|提议|改动|改了|修改|文件|差异|落实|落地|"
    r"\b(?:merg(?:e[ds]?|ing)|clos(?:e[sd]?|ing)|commit|sha|proposal|"
    r"pr|pull\s+request|diff|chang(?:e[ds]?|ing))\b",
    re.I,
)
RELEASE_LIST_OVERVIEW = re.compile(
    r"(?:有哪些|有多少|列出|全部|所有|历次|历史|最近).{0,8}(?:正式版|官方版本|releases?\b)|"
    r"(?:正式版|官方版本|releases?\b).{0,12}(?:清单|列表|有哪些|分别.{0,8}(?:什么时候|哪天|何时))",
    re.I,
)


def _is_release_membership_question(question):
    cleaned = _NON_RELEASE_VERSION.sub(" ", question)
    return bool(RELEASE_MEMBERSHIP.search(cleaned))


is_release_membership_question = _is_release_membership_question


def search_intent(question):
    if NUMBER.search(question) or SHA.search(SNAPSHOT.sub("", question)):
        if _is_release_membership_question(question):
            return "membership"
        if TRACE.search(question) or CHANGE_DETAIL.search(question):
            return "change"
        return None
    if VERSION.search(_NON_RELEASE_VERSION.sub(" ", question)):
        if (
            RELEASE.search(question)
            or RELEASE_DATE.search(question)
            or RELEASE_IDENTITY.search(question)
        ):
            return "release"
        return None
    if any(p.endswith(".py") for p in PATH_PATTERN.findall(question)):
        return "code"
    if DECISION_INTENT.search(question):
        return "decision"
    return None


def inferred_search_intent(question):
    """Infer status/membership/release lookup intent when a natural question omits explicit IDs."""
    if search_intent(question) is not None:
        return None
    if RELEASE_LIST_OVERVIEW.search(question):
        return "release"
    if _is_release_membership_question(question):
        return "membership"
    if STATUS_OR_CHANGE_LOOKUP.search(question):
        return "change"
    return None


def fragment(source, start, end, title=None, detail_url=None):
    item = dict(
        source_id=source["source_id"],
        url=source["url"],
        author=source.get("author"),
        time=source.get("occurred_at"),
        title=title or source.get("title"),
        start=start,
        end=end,
        quote=source["text"][start:end],
    )
    if detail_url:
        item["detail_url"] = detail_url
    return item


def instant(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _array_objects(text):
    """Decode each top-level JSON object while retaining its exact source span."""
    if not text.lstrip().startswith("["):
        return
    decoder = json.JSONDecoder()
    pos = text.index("[") + 1
    while pos < len(text):
        while pos < len(text) and (text[pos].isspace() or text[pos] == ","):
            pos += 1
        if pos == len(text) or text[pos] == "]":
            break
        try:
            row, end = decoder.raw_decode(text, pos)
        except ValueError:
            break
        if isinstance(row, dict):
            yield row, pos, end
        pos = end


def release_records(sources, repo, cutoff):
    """Find offsets of individual Release objects, including paginated frozen responses."""
    url = "https://api.github.com/repos/" + repo + "/releases"
    for source in sources:
        if source["kind"] != "api_response" or source["url"].split("?")[0] != url:
            continue
        for row, start, end in _array_objects(source["text"]):
            published = instant(row.get("published_at"))
            if (
                published
                and row.get("tag_name")
                and (cutoff is None or published <= cutoff)
                and not row.get("draft")
            ):
                yield row, source, start, end


def official_closure_passages(package, paths, subject_ids):
    """Bring forward the single Issue object that supports an official Closes edge."""
    repo = package["manifest"]["repo"]
    related = {rid for path in paths for rid in path["relation_ids"]}
    subjects = set(subject_ids)
    entities = {e["id"]: e for e in package["entities"]}
    evidence = {e["evidence_id"]: e for e in package["evidence"]}
    sources = {s["source_id"]: s for s in package["sources"]}
    passages = {}
    for relation in package["relations"]:
        left, right = relation["from_id"], relation["to_id"]
        if (
            relation["id"] not in related or relation["type"] != "Closes"
            or relation["method"] != "github_api" or subjects.isdisjoint((left, right))
        ):
            continue
        pr = entities[left]["properties"].get("number", entities[left]["key"])
        issue = entities[right]["properties"].get("number", entities[right]["key"])
        for eid in relation["evidence_ids"]:
            item = evidence.get(eid, {})
            source = sources.get(item.get("source_id"))
            if not source or source["kind"] != "api_response" or (
                (source.get("api_metadata") or {}).get("endpoint", source["url"])
                != "https://api.github.com/graphql"
            ):
                continue
            for row, start, end in _array_objects(item["quote"]):
                if graphql_issue_closed_by(row, repo, issue, pr):
                    start, end = start + item["start"], end + item["start"]
                    passages[(source["source_id"], start, end)] = fragment(
                        source, start, end, f"GitHub 官方关闭记录 · Issue #{issue}",
                        f"https://github.com/{repo}/issues/{issue}",
                    )
                    break
    return list(passages.values())


def _release_fields(source, start, end):
    obj = source["text"][start:end]
    # Decode only the object's own keys and values, retaining their original offsets.
    decoder = json.JSONDecoder()
    fields = {}
    pos = 1
    while True:
        while pos < len(obj) and (obj[pos].isspace() or obj[pos] == ","):
            pos += 1
        if pos == len(obj) or obj[pos] == "}":
            break
        key, key_end = decoder.raw_decode(obj, pos)
        value_start = obj.index(":", key_end) + 1
        while obj[value_start].isspace():
            value_start += 1
        _, value_end = decoder.raw_decode(obj, value_start)
        fields[key] = (pos, value_end)
        pos = value_end
    return fields


def release_fragment(row, source, start, end, compact):
    fields = _release_fields(source, start, end)
    selected = [
        fields[k] for k in ("tag_name", "draft", "prerelease", "published_at") if k in fields
    ]
    a, b = min(x[0] for x in selected), max(x[1] for x in selected)
    if compact and b - a > 1000:
        a, b = fields["tag_name"]
    elif b - a > 1800:
        date = fields["published_at"]
        flag = fields.get("prerelease", date)
        a, b = min(date[0], flag[0]), max(date[1], flag[1])
        if b - a > 1800:
            a, b = flag
    detail_url = row.get("html_url") or (
        f"https://github.com/{source['repo']}/releases/tag/{quote(row['tag_name'], safe='')}"
    )
    title = (
        f"{row['tag_name']} · {detail_url} · draft={row.get('draft')}, "
        f"prerelease={row.get('prerelease')}"
    )
    return fragment(source, start + a, start + b, title, detail_url)


def _release_detail_passages(records, question):
    creation = bool(re.search(r"创建|建档|created_at|\bcreated\b", question, re.I))
    notes = bool(re.search(
        r"公告|发布说明|发版说明|更新说明|\brelease notes?\b|\bchangelog\b", question, re.I
    ))
    if not creation and not notes:
        return []
    result = []
    for row, source, start, end in records:
        fields = _release_fields(source, start, end)
        url = row.get("html_url") or source["url"]
        tag = row["tag_name"]
        if creation and row.get("created_at") and "created_at" in fields:
            created = instant(row["created_at"])
            published = instant(row["published_at"])
            if created is not None and published is not None:
                seconds = int((published - created).total_seconds())
                left, right = fields["created_at"]
                result.append(fragment(
                    source, start + left, start + right,
                    f"{tag} · GitHub 记录创建时间 · 距公开发布 {seconds} 秒", url,
                ))
        if notes and "body" in fields and isinstance(row.get("body"), str) and row["body"].strip():
            left, right = fields["body"]
            result.append(fragment(
                source, start + left, start + min(right, left + 1350),
                f"{tag} · GitHub 发布公告正文", url,
            ))
    return result


def python_method_passages(sources, repo, question, *, symbol_hints=None):
    paths = {p for p in PATH_PATTERN.findall(question) if p.endswith(".py")}
    methods = set(PYTHON_METHOD.findall(PATH_PATTERN.sub("", question)))
    hint_pairs: set[tuple[str, str]] = set()
    hint_names: set[str] = set()
    for sym in symbol_hints or ():
        if not isinstance(sym, str) or not sym.strip():
            continue
        cleaned = sym.strip()
        if "." in cleaned:
            cls_name, meth_name = cleaned.split(".", 1)
            hint_pairs.add((cls_name, meth_name))
            hint_names.add(cls_name)
            hint_names.add(meth_name)
        else:
            hint_names.add(cleaned)
    methods |= hint_pairs
    snapshots = SNAPSHOT.findall(question)
    commits = {found[0] for value in snapshots if (found := SHA.search(value))}
    if not snapshots:
        ref_root = f"https://api.github.com/repos/{repo}/git/ref/heads/"
        for source in sources:
            if source["kind"] == "api_response" and source["url"].startswith(ref_root):
                try:
                    commit = json.loads(source["text"])["object"]["sha"]
                except (ValueError, KeyError, TypeError):
                    continue
                if isinstance(commit, str) and SHA.fullmatch(commit):
                    commits.add(commit)
    if len(commits) != 1:
        return []
    commit = next(iter(commits))
    base = f"https://github.com/{repo}/blob/{commit}/"
    urls = {base + path for path in paths}
    if not urls and not methods and not hint_names:
        return []
    candidate_sources = []
    for source in sources:
        if source["kind"] != "code":
            continue
        if urls:
            if source["url"] in urls:
                candidate_sources.append((0, source))
        elif source["url"].startswith(base) and source["url"].endswith(".py"):
            rel_path = source["url"][len(base) :]
            is_test = rel_path.startswith("tests/") or "/test_" in rel_path
            candidate_sources.append((1 if is_test else 0, source))
    candidate_sources.sort(key=lambda item: (item[0], item[1]["url"]))
    passages = []
    seen_urls: set[str] = set()
    for _, source in candidate_sources:
        try:
            tree = ast.parse(source["text"])
        except (SyntaxError, ValueError):
            continue
        offsets = [0]
        for line in source["text"].splitlines(keepends=True):
            offsets.append(offsets[-1] + len(line))

        def _append_node(node, label_name, max_chars=None, *, src=source, line_offsets=offsets):
            start_off = line_offsets[node.lineno - 1]
            end_off = line_offsets[node.end_lineno]
            if max_chars is not None and end_off - start_off > max_chars:
                end_off = start_off + max_chars
            line_url = f"{src['url']}#L{node.lineno}-L{node.end_lineno}"
            if line_url in seen_urls:
                return
            seen_urls.add(line_url)
            passages.append(fragment(
                src, start_off, end_off,
                f"{label_name} · {line_url}", line_url,
            ))

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                class_matched = node.name in hint_names
                matched_member = False
                for member in node.body:
                    if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    if (
                        (node.name, member.name) in methods
                        or (class_matched and member.name in hint_names)
                        or (urls and not methods and not hint_names
                            and member.name.startswith(("load", "dump")))
                    ):
                        _append_node(member, f"{node.name}.{member.name}")
                        matched_member = True
                if not urls and class_matched and not matched_member:
                    _append_node(node, node.name, max_chars=2400)
            elif (
                not urls
                and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in hint_names
            ):
                _append_node(node, node.name)
        if not urls and len(passages) >= 4:
            break
    return passages[:6] if not urls else passages


def targeted_paths(package, identities, intent, depth, limit):
    """Use only recorded relations. Keep the direction and whole Issue→PR→commit paths."""
    entities = {e["id"]: e for e in package["entities"]}
    issues = {i for i in identities if entities[i]["type"] == "Issue"}
    prs = {i: ([i], []) for i in identities if entities[i]["type"] == "PullRequest"}
    paths = []

    def append(nodes, edges):
        if len(edges) <= depth:
            paths.append(dict(entity_ids=nodes, relation_ids=edges))

    for r in package["relations"]:
        if r["type"] in {"Closes", "ClaimsToClose"} and r["to_id"] in issues:
            nodes, edges = [r["to_id"], r["from_id"]], [r["id"]]
            append(nodes, edges)
            prs.setdefault(r["from_id"], (nodes, edges))
        if intent == "release" and r["type"] == "HasRelease" and r["to_id"] in identities:
            append([r["to_id"], r["from_id"]], [r["id"]])
    commits = {}
    for r in package["relations"]:
        if r["type"] == "MergedAs" and r["from_id"] in prs:
            n, e = prs[r["from_id"]]
            nodes, edges = [*n, r["to_id"]], [*e, r["id"]]
            append(nodes, edges)
            commits[r["to_id"]] = (nodes, edges)
    last = "ReachableIn" if intent == "membership" else "Touches"
    for r in package["relations"]:
        if r["type"] == last and r["from_id"] in commits:
            nodes, edges = commits[r["from_id"]]
            append([*nodes, r["to_id"]], [*edges, r["id"]])
    return paths[:limit]


def _index_git_ancestry(sources):
    tips, walks, parents = {}, {}, {}
    for source in sources:
        meta = source.get("git_metadata") or {}
        cmd = meta.get("command", [])
        if source["kind"] != "git_output" or meta.get("returncode") != 0:
            continue
        if cmd[:3] == ["git", "rev-parse", "--verify"] and len(cmd) == 4:
            match = re.fullmatch(r"refs/tags/(.+)\^\{commit\}", cmd[-1])
            if match:
                tips[match[1]] = json.loads(source["text"])["stdout"].strip()
        elif cmd[:2] == ["git", "rev-list"] and len(cmd) == 3 and SHA.fullmatch(cmd[-1]):
            walks[cmd[-1]] = source
        elif cmd[:4] == ["git", "show", "-s", "--format=%H%n%P%n%cI%n%B"] and len(cmd) == 5:
            lines = json.loads(source["text"])["stdout"].splitlines()
            if len(lines) >= 2 and lines[0] == cmd[-1]:
                parents[cmd[-1]] = lines[1].split()
    return tips, walks, parents


def _ancestry_record(index_data, row, merge_sha):
    tips, walks, parents = index_data
    tag = row["tag_name"]
    tip = tips.get(tag)
    walk = walks.get(tip)
    if walk is None:
        return None
    shas = set(json.loads(walk["text"])["stdout"].splitlines())
    if tip not in shas or not all(SHA.fullmatch(h) for h in shas):
        return None
    contains = merge_sha in shas
    if contains:
        verdict = "包含"
        start = walk["text"].index(merge_sha, walk["text"].index('"stdout"'))
        end = start + len(merge_sha)
    else:
        closed = all(h in parents and all(p in shas for p in parents[h]) for h in shas)
        verdict = (
            "冻结历史不包含（已逐项核对所列提交的父记录）"
            if closed
            else "在已存历史中未找到，完整性未确认"
        )
        start = walk["text"].index('"rev-list"')
        end = walk["text"].index("]", start) + 1
    title = f"{tag} → {tip}，单标签 git rev-list 共 {len(shas)} 项；{verdict} {merge_sha}"
    url = f"https://github.com/{walk['repo']}/compare/{merge_sha}...{quote(tag, safe='')}"
    return (contains if contains or closed else None), fragment(walk, start, end, title, url)


def ancestry_fragments(sources, releases, merge_sha):
    """Check each frozen single-tag walk. Prove negative walks closed with parent records."""
    index_data = _index_git_ancestry(sources)
    for row, *_ in releases:
        record = _ancestry_record(index_data, row, merge_sha)
        if record is not None:
            yield record[1]


def _portable_git_passages(package, question, *, formal_scope, want_patch, confirmed_prs,
                           explicit_numbers, rank_map, pr_titles):
    """Keep each official merge record adjacent to its checked releases or changed lines."""
    manifest = package["manifest"]
    index = git_receipts(
        package.get("dataset_dir"), dataset_id=manifest.get("dataset_id", ""),
        repo=manifest["repo"],
    )
    if not index:
        return []
    exact_hints = {
        m.group().casefold() for m in _NON_RELEASE_VERSION.finditer(question)
    }
    ranked = sorted(confirmed_prs, key=lambda number: (
        number not in explicit_numbers,
        -sum(h in pr_titles.get(number, "").casefold() for h in exact_hints),
        rank_map.get(number, len(rank_map)),
        int(number),
    ))
    explicit_shas = set(SHA.findall(SNAPSHOT.sub("", question)))
    excerpt_terms = tokens(question, repo=manifest["repo"])
    result = []
    seen = set()

    def append(source, start, end, title, rank):
        if source["source_id"] not in seen:
            package["sources"].append(source)
            seen.add(source["source_id"])
        result.append({
            **fragment(source, start, end, title, source["url"]),
            "git_check_rank": rank, "portable_git_check": source["git_metadata"]["check"],
        })

    candidates = [(confirmed_prs[num][0], confirmed_prs[num][1]) for num in ranked[:3]]
    if explicit_shas:
        candidates = [(sha, next((items for rev, items in candidates if rev == sha), []))
                      for sha in sorted(explicit_shas)]
    for rank, (sha, api_items) in enumerate(candidates):
        release = index.get((sha, "release_membership")) if formal_scope else None
        patch = index.get((sha, "first_parent_patch")) if want_patch else None
        if not release and not patch:
            continue
        result.extend({**item, "git_check_rank": rank} for item in api_items)
        if release:
            append(release, 0, len(release["text"]), f"冻结正式版逐一核对 · {sha}", rank)
        if patch:
            raw = patch["text"]
            starts = [m.start() for m in re.finditer(r"(?m)^diff --git ", raw)]
            files = list(zip(starts, [*starts[1:], len(raw)], strict=True)) if starts else []
            files.sort(key=lambda bounds: (
                -sum(t in raw[bounds[0]:bounds[1]].casefold() for t in excerpt_terms),
                bounds[0],
            ))
            for left, right in files[:2]:
                # The prefix contains the file path and keeps complete patch lines.
                if right - left > 1200:
                    end = raw.rfind("\n", left, left + 1200)
                    right = end + 1 if end >= left else left
                if right > left:
                    append(patch, left, right, f"Git 逐行补丁（第一父提交 → {sha}）", rank)
    return result


def historical_passages(
    package,
    question,
    intent,
    paths,
    *,
    extra_numbers=None,
    needs_diff=False,
    symbol_hints=None,
    topic_terms=(),
):
    """A and B share direct lookups. Only recorded graph paths supply additional subjects."""
    sources = package["sources"]
    repo = package["manifest"]["repo"]
    if intent == "code":
        return python_method_passages(sources, repo, question, symbol_hints=symbol_hints)
    base = "https://api.github.com/repos/" + repo
    explicit_numbers = set(NUMBER.findall(question))
    ordered_extra = [str(n) for n in (extra_numbers or ()) if str(n).isdigit()]
    extra_set = set(ordered_extra)
    numbers = explicit_numbers | extra_set
    inferred_only = bool(extra_set) and not explicit_numbers
    rank_map = {n: idx for idx, n in enumerate(ordered_extra)}
    graph_ids = {n for path in paths for n in path["entity_ids"]}
    if intent == "decision" and not (graph_ids or numbers):
        return []
    graph_prs, commits, pr_titles = set(), set(), {}
    for entity in package["entities"]:
        if entity["type"] == "PullRequest":
            pr_num = str(entity["properties"].get("number", entity["key"]))
            if entity["properties"].get("title"):
                pr_titles[pr_num] = str(entity["properties"]["title"])
            if entity["id"] in graph_ids:
                graph_prs.add(pr_num)
        if entity["id"] in graph_ids and entity["type"] == "Commit":
            commits.add(entity["properties"].get("sha", entity["key"]))
    cutoff_match = CUTOFF.search(question)
    cutoff_value = cutoff_match[1] if cutoff_match else None
    if cutoff_value and len(cutoff_value) == 10:
        cutoff_value += "T23:59:59.999999Z"
    cutoff = instant(cutoff_value)
    tags = {
        v.lower().removeprefix("v")
        for v in VERSION.findall(_NON_RELEASE_VERSION.sub(" ", question))
    }
    releases = []
    fragments = []
    if intent in {"release", "membership"}:
        records = list(release_records(sources, repo, cutoff))
        for rec in records:
            row = rec[0]
            version = row["tag_name"].lower().removeprefix("v")
            if intent == "release" and version not in tags:
                continue
            if row.get("prerelease") and not (
                intent == "release"
                and (re.search(r"预发布|候选|pre.?release", question, re.I)
                     or re.search(r"(?:rc|a|b)\d+$", version))
            ):
                continue
            releases.append(rec)
        releases.sort(key=lambda rec: (instant(rec[0]["published_at"]), rec[0]["tag_name"]))
        if intent == "release":
            if releases:
                originals = [release_fragment(*r, compact=False) for r in releases]
                return [*originals, *_release_detail_passages(releases, question)]
            official = sorted(
                (r for r in records if not r[0].get("prerelease")),
                key=lambda rec: (instant(rec[0]["published_at"]), rec[0]["tag_name"]),
                reverse=True,
            )
            if not tags:
                # Overview query (e.g. "有哪些正式版，分别什么时候发布") without a specific tag.
                excerpts = [release_fragment(*r, compact=True) for r in official[:10]]
                if excerpts:
                    versions = ", ".join(r[0]["tag_name"] for r in official[:10])
                    excerpts[0]["title"] = (
                        f"已冻结 GitHub Releases 正式版清单（共 {len(official)} 条，按发布倒序）："
                        f"{versions}。{excerpts[0]['title']}"
                    )
                return [*excerpts, *_release_detail_passages(official[:8], question)]
            excerpts = [release_fragment(*r, compact=True) for r in official[:7]]
            if excerpts:
                versions = ", ".join(r[0]["tag_name"] for r in official[:7])
                list_label = "正式记录" if len(official) <= 7 else "最近七条正式记录"
                excerpts[0]["title"] = (
                    f"已冻结 GitHub Releases 中的{list_label}：{versions}。"
                    f"共 {len(official)} 条，结论限于该清单。"
                    f"所问版本在已冻结记录中未找到。{excerpts[0]['title']}"
                )
            return [*excerpts, *_release_detail_passages(official[:7], question)]
    confirmed_prs = {}
    primary_pr_api = []
    secondary_pr_api = []
    primary_body_frags = []
    secondary_body_frags = []
    ranked_pr_api = []
    ranked_body_frags = []
    discussion_fragments = []
    topic = tokens(question, repo=repo, extra_terms=topic_terms)
    english_topics = {
        term for term in topic if re.fullmatch(r"[a-z][a-z0-9_.-]{2,}", term)
    } - {"official", "release", "version", "commit", "patch", "utc", "merge", "github"}
    body_limit = 1200 if inferred_only else 1500
    for source in sources:
        if (
            source["kind"] in {"issue_body", "pr_body"}
            and source["url"].rsplit("/", 1)[-1] in numbers | graph_prs
        ):
            if source["text"] and intent != "decision":
                num = source["url"].rsplit("/", 1)[-1]
                item = fragment(
                    source, 0, min(body_limit, len(source["text"])), source.get("title")
                )
                if intent == "membership":
                    if num in numbers:
                        primary_body_frags.append((rank_map.get(num, 999), num, item))
                    else:
                        secondary_body_frags.append((rank_map.get(num, 999), num, item))
                elif inferred_only:
                    ranked_body_frags.append((rank_map.get(num, 999), num, item))
                else:
                    fragments.append(item)
        if (
            intent in {"membership", "decision", "change"}
            and source["kind"] in {"comment", "review", "review_comment"}
            and english_topics
        ):
            mapped = discussion_mapping(source)
            num = str(mapped["number"]) if mapped is not None else ""
            if num in numbers | graph_prs:
                text = source["text"]
                hits = sorted({text.casefold().find(term) for term in english_topics} - {-1})
                if hits:
                    left, right = max(0, hits[0] - 220), min(len(text), hits[0] + 520)
                    discussion_fragments.append((
                        rank_map.get(num, 999), -len(hits), source["source_id"],
                        fragment(source, left, right, source.get("title")),
                    ))
        if source["kind"] != "api_response" or not source["url"].startswith(base + "/pulls/"):
            continue
        number = source["url"][len(base + "/pulls/") :]
        if number not in numbers | graph_prs:
            continue
        raw = source["text"]
        pr_record = json.loads(raw)
        if pr_record.get("title"):
            pr_titles.setdefault(number, pr_record["title"])
        block = re.search(
            r'(?m)^  "merge_commit_sha": [^\n]+,'
            r'(?:\n  "(?:mergeable|mergeable_state|merged)": [^\n]+,)*\n  "merged_at": [^\n]+',
            raw,
        )
        if block:
            # Include PR number in the GitHub endpoint and both merge fields in one quote.
            pr_label = (
                f"PR #{number} · {pr_titles[number]}" if number in pr_titles else f"PR #{number}"
            )
            detail_url = f"https://github.com/{repo}/pull/{number}"
            merge_title = f"{pr_label} · GitHub 官方合并状态" if inferred_only else None
            item = {
                **fragment(
                    source,
                    *block.span(),
                    title=merge_title,
                    detail_url=detail_url if inferred_only else None,
                ),
                "acquisition_source": "pr_api_lookup",
            }
            pr_evidence = [item]
            merged_sha = pr_record.get("merge_commit_sha") or ""
            if pr_record.get("merged") is True and SHA.fullmatch(merged_sha):
                confirmed_prs[number] = (merged_sha, pr_evidence)
            if (
                intent in {"change", "membership"}
                and '\n  "merged": false,' in block.group()
            ):
                # GitHub's merge fields do not say whether an unmerged PR is open or closed.
                state = re.search(r'(?m)^  "state": "(?:open|closed)"', raw)
                if state:
                    pr_evidence.append({
                        **fragment(
                            source,
                            *state.span(),
                            f"{pr_label} · GitHub 官方状态",
                            detail_url=detail_url if inferred_only else None,
                        ),
                        "acquisition_source": "pr_api_lookup",
                    })
            if intent == "membership":
                if number in numbers:
                    primary_pr_api.append((rank_map.get(number, 999), number, pr_evidence))
                else:
                    secondary_pr_api.append((rank_map.get(number, 999), number, pr_evidence))
            elif inferred_only:
                ranked_pr_api.append((rank_map.get(number, 999), number, pr_evidence))
            else:
                fragments.extend(pr_evidence)

    def _diff_fragments(max_chars=3200):
        matched_sources = []
        for source in sources:
            meta = source.get("git_metadata") or {}
            cmd = meta.get("command", [])
            if (
                cmd[:2] == ["git", "diff-tree"]
                and "--name-status" in cmd
                and cmd[-1] in commits
                and meta.get("returncode") == 0
            ):
                matched_sources.append((cmd[-1], source))
        matched_sources.sort(key=lambda item: (item[0], item[1].get("source_id", "")))
        diff_frags = []
        tail_span = 350 if max_chars >= 1200 else 260
        for sha, source in matched_sources:
            url = f"https://github.com/{repo}/commit/{sha}"
            title = f"文件变更 A 新增 / M 修改 / D 删除 / R 重命名 · {url}"
            raw = source["text"]
            diff_frags.append({
                **fragment(source, 0, min(max_chars, len(raw)), title, url),
                "acquisition_source": "git_diff_lookup",
            })
            if len(raw) > max_chars:
                covered_end = max_chars
                for pattern in (r"(?:src/|lib/)[^\s\\]+", r"(?:tests?/|test_)[^\s\\]+"):
                    if re.search(pattern, raw[max_chars:covered_end]):
                        continue
                    match = re.search(pattern, raw[covered_end:])
                    if match:
                        at = covered_end + match.start()
                        win_start = max(0, at - 40)
                        win_end = min(len(raw), at + tail_span)
                        diff_frags.append({
                            **fragment(source, win_start, win_end, title, url),
                            "acquisition_source": "git_diff_lookup",
                        })
                        covered_end = max(covered_end, win_end)
        return diff_frags

    if intent == "membership":
        for _, _, items in sorted(primary_pr_api, key=lambda x: (x[0], x[1])):
            fragments.extend(items)
        for _, _, items in sorted(secondary_pr_api, key=lambda x: (x[0], x[1])):
            fragments.extend(items)
        if commits and (CHANGE_DETAIL.search(question) or needs_diff):
            diff_max = 1600 if len(commits) == 1 else max(500, 1800 // len(commits))
            fragments.extend(_diff_fragments(max_chars=diff_max))
        sorted_commits = sorted(commits)
        priority_ancestry: dict[int, list[dict]] = {}
        secondary_ancestry: dict[int, list[dict]] = {}
        priority_indices: list[int] = []

        def _add_priority(idx: int) -> None:
            if 0 <= idx < len(releases) and idx not in priority_indices:
                priority_indices.append(idx)

        asked_indices: list[int] = []
        for idx, rec in enumerate(releases):
            if rec[0]["tag_name"].lower().removeprefix("v") in tags:
                asked_indices.append(idx)
                _add_priority(idx)

        latest_idx = len(releases) - 1 if releases else None
        if sorted_commits and releases:
            index_data = _index_git_ancestry(sources)
            for sha in sorted_commits:
                status_by_idx: dict[int, bool] = {}
                frags_by_idx: dict[int, dict] = {}
                for idx, rec in enumerate(releases):
                    record = _ancestry_record(index_data, rec[0], sha)
                    if record is None:
                        continue
                    contains, frag = record
                    status_by_idx[idx] = contains
                    frags_by_idx[idx] = frag
                commit_targets: set[int] = set(asked_indices)
                first_pos = next(
                    (i for i in range(len(releases)) if status_by_idx.get(i) is True),
                    None,
                )
                if first_pos is not None:
                    prev_neg = next(
                        (
                            i
                            for i in range(first_pos - 1, -1, -1)
                            if status_by_idx.get(i) is False
                        ),
                        None,
                    )
                    if prev_neg is not None:
                        _add_priority(prev_neg)
                        commit_targets.add(prev_neg)
                    _add_priority(first_pos)
                    commit_targets.add(first_pos)
                else:
                    last_neg = next(
                        (
                            i
                            for i in range(len(releases) - 1, -1, -1)
                            if status_by_idx.get(i) is False
                        ),
                        None,
                    )
                    if last_neg is not None:
                        _add_priority(last_neg)
                        commit_targets.add(last_neg)
                if latest_idx is not None:
                    commit_targets.add(latest_idx)
                for idx, frag in frags_by_idx.items():
                    if idx in commit_targets:
                        priority_ancestry.setdefault(idx, []).append(frag)
                    else:
                        secondary_ancestry.setdefault(idx, []).append(frag)

        if latest_idx is not None:
            _add_priority(latest_idx)

        priority_set = set(priority_indices)
        for idx in priority_indices:
            fragments.append(release_fragment(*releases[idx], compact=True))
            fragments.extend(priority_ancestry.get(idx, ()))
        for _, _, item in sorted(primary_body_frags, key=lambda x: (x[0], x[1])):
            fragments.append(item)
        for _, _, item in sorted(secondary_body_frags, key=lambda x: (x[0], x[1])):
            fragments.append(item)
        remaining_indices = [idx for idx in range(len(releases)) if idx not in priority_set]
        for idx in remaining_indices:
            fragments.append(release_fragment(*releases[idx], compact=True))
        for idx in priority_indices:
            fragments.extend(secondary_ancestry.get(idx, ()))
        for idx in remaining_indices:
            fragments.extend(secondary_ancestry.get(idx, ()))
    elif inferred_only:
        for _, _, items in sorted(ranked_pr_api, key=lambda x: (x[0], x[1])):
            fragments.extend(items)
        for _, _, item in sorted(ranked_body_frags, key=lambda x: (x[0], x[1])):
            fragments.append(item)
        diff_max = 1200 if len(commits) > 1 else 2400
        fragments.extend(_diff_fragments(max_chars=diff_max))
    else:
        fragments.extend(_diff_fragments(max_chars=3200))
    want_patch = bool(needs_diff or LINE_DIFF.search(question))
    formal_scope = intent == "membership" and not cutoff_match
    if formal_scope or want_patch:
        portable = _portable_git_passages(
            package, question, formal_scope=formal_scope, want_patch=want_patch,
            confirmed_prs=confirmed_prs, explicit_numbers=explicit_numbers,
            rank_map=rank_map, pr_titles=pr_titles,
        )
        leading = [item for item in portable if item.get("git_check_rank") == 0]
        others = [item for item in portable if item.get("git_check_rank") != 0]
        prioritize_discussion = bool(portable) and (
            inferred_only or re.search(r"讨论|评审|评论|reason|review|comments?", question, re.I)
        )
        body_items = sorted(primary_body_frags or ranked_body_frags, key=lambda item: item[:2])
        discussions = sorted(discussion_fragments, key=lambda item: item[:3])
        fragments = [
            *leading,
            *(item[-1] for item in body_items[:2] if prioritize_discussion),
            *(item[-1] for item in discussions[:3] if prioritize_discussion),
            *others, *fragments,
        ]
    return fragments


def decision_paths(package, question, limit=12, *, include_change_paths=True, extra_terms=None):
    """Select decisions by general IDF-weighted topic match, then expand 1-hop."""
    repo = (package.get("manifest") or {}).get("repo")
    topic = decision_terms(question, repo=repo)
    extra_topic = (
        decision_terms(" ".join(str(t) for t in extra_terms), repo=repo)
        if extra_terms
        else set()
    )
    entities = {e["id"]: e for e in package["entities"]}
    sources = {s["source_id"]: s for s in package["sources"]}
    evidence = {e["evidence_id"]: e for e in package["evidence"]}
    all_decisions = [e for e in package["entities"] if e["type"] == "Decision"]
    if not all_decisions:
        return []

    # Corpus-level IDF across all Decision nodes (zero repo-specific keywords).
    df = Counter()
    doc_meta = {}
    for decision in all_decisions:
        props = decision["properties"]
        subject = entities.get(props.get("subject_id"), {})
        title = subject.get("properties", {}).get("title") or ""
        title_terms = decision_terms(title)
        stmt_terms = decision_terms(props.get("statement") or "")
        rat_terms = decision_terms(props.get("rationale") or "")
        all_t = title_terms | stmt_terms | rat_terms
        for t in all_t:
            df[t] += 1
        doc_meta[decision["id"]] = (title_terms, stmt_terms, rat_terms, all_t)

    n_docs = len(all_decisions)
    idf = {t: math.log((n_docs + 1) / (count + 1)) + 1.0 for t, count in df.items()}

    # Pre-index execution links for scoring & 1-hop graph expansion.
    exec_subjects = set()
    thread_links = {}
    for edge in package["relations"]:
        etype = edge["type"]
        if etype in {"ClaimsToClose", "Closes", "MergedAs", "Touches"}:
            exec_subjects.add(edge["from_id"])
            exec_subjects.add(edge["to_id"])
        if etype in {"ClaimsToClose", "Closes"}:
            thread_links.setdefault(edge["from_id"], set()).add(edge["to_id"])
            thread_links.setdefault(edge["to_id"], set()).add(edge["from_id"])

    asks_rejected = bool(re.search(r"拒绝|否定|rejected|declined|not merged", question, re.I))
    asks_accepted = bool(
        re.search(r"最终|采纳|合并|改用|落地|accepted|merged|adopted|instead", question, re.I)
    )
    asks_removed = bool(
        re.search(r"移除|弃用|删除|改用|替换|removed?|deprecated?|replac\w*", question, re.I)
    )

    def score_decision(decision_id, props, matched_terms):
        title_t, stmt_t, rat_t, _ = doc_meta[decision_id]
        s = 0.0
        for term in matched_terms:
            w = idf.get(term, 1.0)
            if term in title_t:
                s += 2.5 * w
            if term in stmt_t:
                s += 2.0 * w
            if term in rat_t:
                s += 1.2 * w
        if props.get("rationale_status") == "stated":
            s += 1.0
        if props.get("subject_id") in exec_subjects:
            s += 1.2
        if asks_accepted and props.get("status") == "accepted":
            s += 1.5
        if asks_rejected and props.get("status") == "rejected":
            s += 1.5
        if asks_removed and props.get("action") in {"remove", "deprecate", "change"}:
            s += 1.0
        return s

    def earliest_time(props):
        times = [sources[evidence[i]["source_id"]].get("occurred_at") or ""
                 for i in props.get("statement_evidence_ids", [])
                 if i in evidence and evidence[i]["source_id"] in sources]
        return min(times, default="")

    seed_rows = []
    for decision in all_decisions:
        props = decision["properties"]
        _, _, _, all_t = doc_meta[decision["id"]]
        if topic:
            if not (topic <= all_t):
                continue
            rel_score = score_decision(decision["id"], props, topic)
            if extra_topic:
                rel_score += sum(0.6 * idf.get(t, 1.0) for t in (extra_topic - topic) & all_t)
        elif extra_topic:
            matched = extra_topic & all_t
            if not matched:
                continue
            min_hits = min(2, len(extra_topic))
            if len(matched) < min_hits and not any(idf.get(t, 0.0) >= 3.0 for t in matched):
                continue
            rel_score = score_decision(decision["id"], props, matched)
        else:
            if asks_rejected and props.get("status") != "rejected":
                continue
            if asks_removed and props.get("action") not in {"remove", "deprecate"}:
                continue
            if props.get("rationale_status") != "stated":
                continue
            rel_score = 1.0 if props.get("subject_id") in exec_subjects else 0.0
        seed_rows.append((-rel_score, earliest_time(props), decision["id"], props))

    # Fallback only when >= 3 topic terms and all rare terms + >= 2 terms match
    # (never on 1-2 term queries).
    if topic and not seed_rows and len(topic) >= 3:
        rarest = max(topic, key=lambda t: idf.get(t, 0.0))
        if df.get(rarest, 0) > 0:
            for decision in all_decisions:
                _, _, _, all_t = doc_meta[decision["id"]]
                matched = topic & all_t
                if rarest in matched and len(matched) >= 2:
                    props = decision["properties"]
                    rel_score = score_decision(decision["id"], props, matched)
                    seed_rows.append((-rel_score, earliest_time(props), decision["id"], props))

    if not seed_rows:
        return []

    distinct = {}
    for row in sorted(seed_rows):
        distinct.setdefault((row[3].get("subject_id"), row[3].get("status")), row)

    active_topic = topic or extra_topic
    effective_limit = min(limit, 8) if active_topic else limit
    seed_chosen = list(distinct.values())[:effective_limit]

    # Stage 2: 1-hop graph neighbors + high-IDF co-topic expansion from top seed decisions.
    if active_topic and seed_chosen:
        top_seeds = seed_chosen[:4]
        linked_subjects = {
            neighbor
            for _, _, _, props in top_seeds
            for neighbor in thread_links.get(props.get("subject_id"), ())
        }
        rare_freq = Counter()
        rare_cutoff = max(5, int(0.03 * n_docs))
        for _, _, _, props in seed_chosen[:4]:
            title_t, stmt_t, _, _ = doc_meta[
                next(d for _, _, d, pr in seed_chosen[:4] if pr is props)
            ]
            for t in (title_t | stmt_t) - active_topic:
                if 2 <= df.get(t, 0) <= rare_cutoff and idf.get(t, 1.0) >= 3.0:
                    rare_freq[t] += 1
        shared_rare = {t: freq for t, freq in rare_freq.items() if freq >= 2}
        pool_rare = shared_rare or rare_freq
        top_rare = {
            t
            for t, _ in sorted(
                ((t, freq * idf[t]) for t, freq in pool_rare.items()),
                key=lambda x: (-x[1], x[0]),
            )[:6]
        }
        long_topic = {t for t in active_topic if len(t) >= 4}
        existing_keys = {(row[3].get("subject_id"), row[3].get("status")) for row in seed_chosen}
        expanded = []
        for decision in all_decisions:
            props = decision["properties"]
            key = (props.get("subject_id"), props.get("status"))
            if key in existing_keys:
                continue
            title_t, stmt_t, _, all_t = doc_meta[decision["id"]]
            is_linked = props.get("subject_id") in linked_subjects
            rare_hit = top_rare & all_t
            compound_hit = {
                t for t in long_topic
                if any(t in w and t != w for w in (title_t | stmt_t))
            }
            if not is_linked and not rare_hit and not compound_hit:
                continue
            exp_score = (
                score_decision(decision["id"], props, rare_hit)
                + sum(1.5 * idf.get(t, 1.0) for t in compound_hit)
                + (3.0 if is_linked else 0.0)
            )
            expanded.append((-exp_score, earliest_time(props), decision["id"], props))
        if expanded:
            exp_distinct = {}
            for row in sorted(expanded):
                exp_distinct.setdefault((row[3].get("subject_id"), row[3].get("status")), row)
            # Reserve slots for top seeds and splice in the highest-scoring expanded neighbors.
            keep_seeds = seed_chosen[: max(2, effective_limit - min(4, len(exp_distinct)))]
            chosen = [*keep_seeds, *list(exp_distinct.values())][:effective_limit]
        else:
            chosen = seed_chosen
    else:
        chosen = seed_chosen

    paths, subjects = [], set()
    outgoing = {}
    for edge in package["relations"]:
        if edge["type"] in {"ABOUT", "EVIDENCED_BY"}:
            outgoing.setdefault(edge["from_id"], []).append(edge)
    for _, _, did, props in chosen:
        subjects.add(props["subject_id"])
        for edge in outgoing.get(did, []):
            paths.append(dict(entity_ids=[did, edge["to_id"]], relation_ids=[edge["id"]]))
    if not include_change_paths:
        return paths
    return [*paths, *targeted_paths(package, subjects, "change", 3, 50)]


def decision_passages(package, question, paths, *, needs_release=False, needs_diff=False,
                       extra_numbers=None, topic_terms=()):
    """Prioritize exact discussion and execution excerpts; status comes from the original text."""
    ordered_decisions = []
    seen_decisions = set()
    for p in paths:
        did = p["entity_ids"][0]
        if did.startswith("Decision:") and did not in seen_decisions:
            seen_decisions.add(did)
            ordered_decisions.append(did)
    decision_rank = {did: idx for idx, did in enumerate(ordered_decisions)}
    sources = {s["source_id"]: s for s in package["sources"]}
    evidence = {e["evidence_id"]: e for e in package["evidence"]}
    windows = {}
    sid_rank = {}
    for entity in package["entities"]:
        if entity["id"] not in decision_rank:
            continue
        rank = decision_rank[entity["id"]]
        props = entity["properties"]
        for id_ in [
            *props.get("statement_evidence_ids", []),
            *props.get("rationale_evidence_ids", []),
        ]:
            if id_ not in evidence:
                continue
            item = evidence[id_]
            sid = item["source_id"]
            if sid not in sources:
                continue
            sid_rank[sid] = min(sid_rank.get(sid, rank), rank)
            size = len(sources[sid]["text"])
            bounds = (0, size) if size <= 1800 else (
                max(0, item["start"] - 250), min(size, item["end"] + 380)
            )
            windows.setdefault(sid, []).append(bounds)

    discussion = []
    for sid, intervals in windows.items():
        merged = []
        for start, end in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1] = merged[-1][0], max(end, merged[-1][1])
            else:
                merged.append((start, end))
        discussion.extend({**fragment(sources[sid], a, b), "acquisition_source": "graph_relation"}
                          for a, b in merged)
    discussion.sort(
        key=lambda f: (sid_rank.get(f["source_id"], 999), f["time"] or "", f["url"], f["start"])
    )
    want_release = bool(needs_release or _is_release_membership_question(question))
    execution = historical_passages(
        package,
        question,
        "membership" if want_release else "decision",
        paths,
        needs_diff=needs_diff,
        extra_numbers=extra_numbers,
        topic_terms=topic_terms,
    )
    leading = [item for item in execution if item.get("git_check_rank") == 0]
    if leading:
        others = [item for item in execution if item.get("git_check_rank") != 0]
        # Keep the strongest PR receipt and its discussion rationale in the same window.
        return [*leading, *discussion[:3], *others, *discussion[3:]]
    # Reserve space so official API/diff/release proofs are not crowded out past 12,000 chars.
    lead_budget = 5500 if want_release else 7500
    lead_discussion, tail_discussion, used = [], [], 0
    for frag in discussion:
        if used + len(frag["quote"]) <= lead_budget:
            lead_discussion.append(frag)
            used += len(frag["quote"])
        else:
            tail_discussion.append(frag)
    return [*lead_discussion, *execution, *tail_discussion]
