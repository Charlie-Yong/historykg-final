import json
import re

import pytest

from historykg.contracts import SourceDocument
from historykg.graph.store import GraphStore
from historykg.io import make_source, write_jsonl
from historykg.query.agent_tools import GraphToolbox
from historykg.query.frozen_git import FILENAME
from historykg.query.frozen_index import _populate_source_index, verify_index

from test_graph_query import graph_config, loaded, sample  # shared isolated integration fixtures


REPO = "example/workbench"
DATASET = "dataset:agent-test"
HEAD = "a" * 40
COMMIT = "b" * 40
STAMP = "2026-11-30T00:00:00Z"


@pytest.fixture
def frozen_agent_data(tmp_path):
    sources, entities, relations, evidence, receipts = [], [], [], [], []
    github = f"https://github.com/{REPO}"
    api = f"https://api.github.com/repos/{REPO}"

    def make(kind, key, text, *, url=None, **attrs):
        source = make_source(
            dataset_id=DATASET, repo=REPO, kind=kind, text=text, url=url or f"{github}/{key}",
            origin_key=key, retrieved_at=STAMP, **attrs,
        )
        return SourceDocument.model_validate(source).model_dump()

    def source(kind, key, text, **attrs):
        record = make(kind, key, text, **attrs)
        sources.append(record)
        return record

    def api_source(endpoint, value):
        return source("api_response", endpoint, json.dumps(value, ensure_ascii=False, indent=2),
                      url=f"{api}/{endpoint}", trust_tier="authoritative",
                      api_metadata={"method": "GET", "endpoint": f"{api}/{endpoint}",
                                    "params": {}, "response_status": 200})

    for number, title, merged in [
        (7, "Timestamp UTC normalization", True),
        (8, "Timestamp UTC normalization alternative", False),
        (9, "Maintenance", False),
    ]:
        body = " ".join(["timestamp utc normalization"] * 90) if number == 9 else ""
        api_source(f"pulls/{number}", {"number": number, "title": title, "state": "closed",
                                      "merged": merged, "merge_commit_sha": COMMIT, "body": body,
                                      "merged_at": STAMP if merged else None, "review_comments": 0})
        source("pr_body", f"body:{number}", body, title=title, url=f"{github}/pull/{number}")
        entities.append({"id": f"pr{number}", "type": "PullRequest",
                         "properties": {"number": number, "title": title, "state": "closed",
                                        "merged": merged}})

    api_source("issues/4", {"number": 4, "state": "closed", "title": "Clock shifts"})
    api_source("issues/7", {"number": 7, "state": "closed", "pull_request": {}})
    entities.extend([
        {"id": "issue4", "type": "Issue", "properties": {"number": 4, "state": "closed"}},
        {"id": "sha", "type": "Commit", "properties": {"sha": COMMIT}},
        {"id": "file", "type": "File", "properties": {"path": "src/clock.py", "commit_sha": HEAD}},
        {"id": "function", "type": "Function", "properties": {"name": "utc",
                                                               "qualified_name": "Clock.utc"}},
        {"id": "decision", "type": "Decision", "properties": {"statement": "Normalize timestamp",
                                                              "status": "accepted", "action": "adopt"}},
    ])
    for kind, suffix, text, date in [
        ("review_comment", "discussion_r8", "尾评😀é，说明 UTC 的取舍。", "2026-11-05"),
        ("comment", "issuecomment-2", "首评" * 9000, "2026-11-03"),
        ("review", "pullrequestreview-2", "评审建议", "2026-11-04"),
    ]:
        source(kind, suffix, text, url=f"{github}/pull/7#{suffix}", occurred_at=date + "T00:00:00Z")
    tags = [
        {"tag_name": "1.0", "published_at": "2026-11-01T00:00:00Z", "draft": False,
         "prerelease": False, "body": "旧版"},
        {"tag_name": "1.1", "published_at": "2026-11-09T00:00:00Z", "draft": False,
         "prerelease": False, "body": "新功能😀\n完整公告", "created_at": "2026-11-08T00:00:00Z",
         "html_url": f"{github}/releases/tag/1.1", "name": "November"},
        {"tag_name": "2.0rc1", "published_at": "2026-11-15T00:00:00Z", "prerelease": True,
         "draft": False, "body": "预发布"},
        {"tag_name": "2.0", "published_at": None, "draft": True, "body": "草稿"},
    ]
    api_source("releases", tags)
    entities.extend([
        {"id": "release", "type": "Release", "properties": {"tag": "1.1"}},
        {"id": "project", "type": "Project", "properties": {}},
        {"id": "old_file", "type": "File", "properties": {"path": "src/clock.py", "commit_sha": COMMIT}},
    ])
    code = source("code", f"code:{HEAD}:src/clock.py", "表计 = 1\n\ndef utc():\n    pass\n")
    cmd = ["git", "ls-tree", "-r", "--name-only", "-z", HEAD]
    source("git_output", "tree", json.dumps({
        "command": cmd, "returncode": 0, "stdout": "pyproject.toml\0src/clock.py\0README.md\0",
    }), git_metadata={"command": cmd, "returncode": 0}, trust_tier="authoritative")
    evidence.append({"evidence_id": "line", "dataset_id": DATASET, "source_id": code["source_id"],
                     "start": 0, "end": 6, "quote": code["text"][:6]})
    graphql = source("api_response", "graphql", json.dumps([{
        "__typename": "Issue", "number": 4, "closed": True, "repository": {"nameWithOwner": REPO},
        "closedByPullRequestsReferences": {"nodes": [{
            "__typename": "PullRequest", "number": 7, "url": f"{github}/pull/7",
        }]},
    }], indent=2), url="https://api.github.com/graphql", trust_tier="authoritative",
        api_metadata={"method": "POST", "endpoint": "https://api.github.com/graphql",
                      "params": {"query": "{ viewer { login } }"}, "response_status": 200})
    evidence.append({"evidence_id": "official", "dataset_id": DATASET,
                     "source_id": graphql["source_id"], "start": 0, "end": len(graphql["text"]),
                     "quote": graphql["text"]})
    for edge, left, right in [
        ("Closes", "pr7", "issue4"), ("ClaimsToClose", "pr8", "issue4"),
        ("MergedAs", "pr7", "sha"), ("Touches", "sha", "file"), ("Defines", "file", "function"),
        ("ABOUT", "decision", "pr7"), ("HasRelease", "project", "release"),
        ("MentionsPR", "release", "pr7"),
    ]:
        relations.append({"id": edge, "type": edge, "from_id": left, "to_id": right,
                          "evidence_ids": {"Defines": ["line"], "Closes": ["official"]}.get(edge, [])})
    for i in range(14):
        identity = f"old_commit{i}"
        entities.append({"id": identity, "type": "Commit", "properties": {"sha": f"{i:040x}"}})
        relations.append({"id": f"ancestry{i}", "type": "ReachableIn", "from_id": identity,
                          "to_id": "release", "evidence_ids": []})

    checks = [
        dict(tag_name=row["tag_name"], published_at=row["published_at"],
             contains=index == 1, commit_count=2, tip=HEAD)
        for index, row in enumerate(tags[:2])
    ]
    patch = "diff --git a/src/clock.py b/src/clock.py\n@@ -1 +1 @@\n-旧\n+新😀\n"
    header = "变更文件清单（git diff --name-status）\nM\tsrc/clock.py\nD\told.cfg\n\n"
    other_tag = dict(tag_name="2.0rc1", tag_kind="预发布(prerelease=true)",
                     committed_at=STAMP, tip=HEAD, commit_count=2, contains=True)
    for check, body, metadata in [
        ("release_membership", "最早正式版：1.1\n" + "\n".join(
            f"{row['tag_name']} · {row['published_at']} · {HEAD} · 2 个提交 · "
            f"{'包含' if row['contains'] else '不包含'} {COMMIT}" for row in checks) +
         f"\n\n其他冻结 GitHub 预发布及仓库历史标签（按端点提交时间排序）\n"
         f"2.0rc1 · 预发布(prerelease=true) · {STAMP} · {HEAD} · 2 个提交 · 包含 {COMMIT}\n",
         {"releases": checks, "other_tags": [other_tag]}),
        ("first_parent_patch", header + patch, {"first_parent": HEAD, "name_status_end": len(header)}),
    ]:
        receipts.append(make("git_output", check, body, trust_tier="authoritative",
                             git_metadata={"commit_sha": COMMIT, "check": check, **metadata}))
    receipts.append(make(
        "code", f"portable-git:file_snapshot:{HEAD}:pyproject.toml", "[build-system]\n",
        git_metadata={"commit_sha": HEAD, "check": "file_snapshot", "path": "pyproject.toml"},
    ))
    write_jsonl(tmp_path / FILENAME, receipts)
    scoped = f"sqlite:///{tmp_path / 'frozen.sqlite3'}"
    _populate_source_index(scoped, sources)
    manifest = {"dataset_id": DATASET, "repo": REPO, "default_branch_sha": HEAD}
    package = {"entities": entities, "relations": relations, "evidence": evidence}
    return package, scoped, tmp_path, manifest


@pytest.fixture
def toolbox(frozen_agent_data):
    return make_toolbox(frozen_agent_data)


def make_toolbox(data, mode="kg_agent"):
    graph, scoped, directory, manifest = data
    return GraphToolbox(graph, scoped, directory, manifest=manifest, ablation_mode=mode)


def test_search_prioritizes_empty_title_and_matches_symbol_and_short_fts(toolbox):
    rows = toolbox.search_graph(["timestamp UTC", "repository official evidence"])["items"]
    assert {row["ref"] for row in rows[:2]} == {"PR#7", "PR#8"}
    assert rows[0]["state"] == "closed" and rows[0]["source_id"]
    assert any("decisions" in row for row in rows[:2])
    assert rows[0]["entity_type"] == "PullRequest"
    assert rows[0]["graph_summary"]["changed_file_count"] == 1
    assert any(link["ref"] == "Issue#4" for link in rows[0]["graph_summary"]["links"])
    assert toolbox.search_graph(["PR#7"], limit=3)["items"][1]["linked_from"][0]["ref"] == "PR#7"
    assert toolbox.search_graph(["Clock.utc"], kinds=["Function"])["items"][0]["ref"] == "Function:Clock.utc"
    assert toolbox.search_graph(["timestamp"], kinds=["Decision"])["items"][0]["action"] == "adopt"
    # A two-character term comes from the separate short-token SQLite index.
    assert toolbox.search_graph(["尾评"])["items"][0]["ref"] == "PR#7"
    assert toolbox.search_graph(["nowhere_unsupported"])["items"] == []


def test_inspect_compares_related_official_states_and_preserves_path_types(toolbox):
    inspected = toolbox.inspect_graph_entity(["PR#7", "Issue#4", "Function:utc"])
    rows = inspected["items"]
    assert any(row.get("ref") == "PR#8" and not row["merged"]
               and row["reasons"] == ["shared_issue", "similar_title"] for row in rows)
    assert any(row.get("ref") == "PR#7" and row.get("merged") is True for row in rows)
    assert any(row.get("ref") == "Issue#4" and row["properties"]["state"] == "closed" for row in rows)
    assert any(row.get("nodes") == ["PR#7", f"Commit:{COMMIT}", "File:src/clock.py"]
               for row in rows)
    labels = {edge["type"]: edge["evidence_level"] for row in rows for edge in row.get("edges", [])}
    assert labels["Closes"] == labels["MergedAs"] == "官方API"
    assert labels["ClaimsToClose"] == "文本声称" and labels["Defines"] == "AST静态"
    graphql = next(row["passage"] for row in rows
                   if row.get("passage", {}).get("evidence_role") == "official_graphql_closes")
    assert json.loads(graphql["quote"])["closedByPullRequestsReferences"]["nodes"][0]["number"] == 7
    assert "line" in toolbox.path_evidence
    before = len(toolbox.evidence_pool)
    toolbox.inspect_graph_entity(["PR#7", "Issue#4", "Function:utc"])
    assert len(toolbox.evidence_pool) == before


def test_read_pages_entire_thread_and_exact_release_and_file(toolbox):
    result = toolbox.read_source(["PR#7"])
    first, continuation = result["items"], result["next_offsets"]["PR#7"]
    assert not any("尾评" in row.get("passage", {}).get("quote", "") for row in first)
    tail = toolbox.read_source(["PR#7"], offset=continuation)
    assert not tail["next_offsets"]
    remaining = "".join(row["passage"]["quote"] for row in tail["items"] if "passage" in row)
    assert "评审建议尾评😀é，说明 UTC 的取舍。" in remaining
    result = toolbox.read_source(["Release:1.1", "File:pyproject.toml", f"File:src/clock.py@{HEAD[:9]}"])
    release = json.loads(result["items"][0]["passage"]["quote"])
    assert release["body"] == "新功能😀\n完整公告" and release["created_at"]
    both_files = [row["passage"] for row in result["items"][1:]]
    assert both_files[0]["quote"] == "[build-system]\n"
    assert both_files[1]["start_line"] == 1 and both_files[1]["end_line"] == 4
    direct = toolbox.read_source([f"Source:{both_files[0]['source_id']}"])
    assert direct["items"][0]["passage"]["passage_id"] == both_files[0]["passage_id"]
    for passage in toolbox.evidence_pool:
        source = toolbox.source_by_id[passage["source_id"]]
        assert source["text"][passage["start"]:passage["end"]] == passage["quote"]


def test_git_evidence_preserves_release_boundary_and_blocks_unmerged_sha(toolbox):
    result = toolbox.check_git_evidence(["PR#7", "PR#8", f"Commit:{COMMIT[:8]}"], max_patch_chars=24)
    items = result["items"]
    summary = next(row for row in items if row.get("target") == "PR#7" and "earliest_formal_release" in row)
    assert summary["earliest_formal_release"] == "1.1"
    assert summary["previous_excluding_release"] == "1.0"
    assert {row["release_check"]["tag_name"] for row in items if "release_check" in row} == {"1.0", "1.1"}
    assert any(row.get("other_tag_check", {}).get("tag_name") == "2.0rc1" for row in items)
    header = next(row["passage"] for row in items
                  if row.get("passage", {}).get("evidence_role") == "first_parent_name_status")
    assert header["start"] == 0 and "D\told.cfg" in header["quote"]
    assert any(row.get("status") == "not_merged" and row["target"] == "PR#8" for row in items)
    assert all("patch_status" not in row for row in items if row["target"] == "PR#8")
    tail = toolbox.check_git_evidence(["PR#7"], offset=result["next_patch_offsets"]["PR#7"])
    assert any(row.get("passage", {}).get("quote", "").endswith("+新😀\n") for row in tail["items"])


def test_inventory_can_disprove_false_premise_with_full_frozen_tree(toolbox):
    files = toolbox.list_project_inventory("files", "Cargo")
    assert files["total"] == 3 and files["match_count"] == 0 and files["complete"]
    quoted = files["items"][0]["passage"]["quote"]
    assert sorted(json.loads(quoted)["stdout"].strip("\0").split("\0")) == [
        "README.md", "pyproject.toml", "src/clock.py"
    ]
    matching = toolbox.list_project_inventory("files", ".py")
    assert matching["match_count"] == 1 and {"path": "src/clock.py"} in matching["items"]
    releases = toolbox.list_project_inventory("releases")
    assert releases["total"] == 4
    assert any(row.get("draft") for row in releases["items"])
    assert any(row.get("passage", {}).get("quote", "").startswith("[") for row in releases["items"])
    assert [json.loads("{" + r["passages"][0]["quote"] + "}")["tag_name"]
            for r in releases["items"] if r.get("kind") == "release"] == ["2.0rc1", "1.1", "1.0", "2.0"]
    decisions = toolbox.list_project_inventory("decisions", "accepted")
    assert [row["entity_id"] for row in decisions["items"]] == ["decision"]


def test_release_inspection_caps_ancestry_without_hiding_direct_links(toolbox):
    result = toolbox.inspect_graph_entity(["Release:1.1"], depth=2)
    assert result["items"][0]["reachable_commit_count"] == 14
    edges = [edge["type"] for row in result["items"] for edge in row.get("edges", [])]
    assert edges.count("ReachableIn") == 5
    assert "MentionsPR" in edges and "HasRelease" in edges
    assert result["next_path_offsets"] == {}


@pytest.mark.parametrize("mode", ["kg_agent", "text_agent"])
def test_thread_cross_resolution_and_frozen_discussion_counts(frozen_agent_data, mode):
    box = make_toolbox(frozen_agent_data, mode)
    read = box.read_source(["Issue#7", "PR#4"])["items"]
    pr = next(row for row in read if row.get("resolved_ref") == "PR#7")
    assert pr["frozen_discussion_counts"] == dict(body=1, comments=1, reviews=1, review_comments=1)
    assert {f for p in pr["passages"] if p["evidence_role"] == "official_pr_status"
            for f in p["fields"]} >= {"state", "merged", "merged_at", "merge_commit_sha"}
    assert any(row.get("resolved_ref") == "Issue#4" for row in read)
    assert any(row.get("resolved_ref") == "PR#7" for row in box.check_git_evidence(["Issue#7"])["items"])
    if mode == "kg_agent":
        rows = box.inspect_graph_entity(["Issue#7", "File:src/clock.py"])["items"]
        file_row = next(r for r in rows if r.get("resolved_ref", "").startswith("File:"))
        assert file_row["resolved_ref"] == f"File:src/clock.py@{HEAD}"
        assert file_row["historical_snapshot_refs"] == [f"File:src/clock.py@{COMMIT}"]
        assert next(r for r in rows if r.get("resolved_ref") == "PR#7")[
            "frozen_discussion_counts"] == pr["frozen_discussion_counts"]


def test_text_agent_avoids_all_graph_lookups(frozen_agent_data):
    toolbox = make_toolbox(frozen_agent_data, "text_agent")
    toolbox.graph = None
    assert "inspect_graph_entity" not in toolbox.tools
    assert all("entity_id" not in row
               for row in toolbox.search_graph(["timestamp"])["items"])
    assert toolbox.check_git_evidence([f"Commit:{COMMIT[:8]}"])["items"]
    with pytest.raises(ValueError, match="盘点"):
        toolbox.list_project_inventory("decisions")
    with pytest.raises(ValueError, match="工具"):
        toolbox.inspect_graph_entity(["PR#7"])


def test_graph_toolbox_traverses_real_neo4j_without_snapshot(sample, graph_config, monkeypatch):
    _, dataset = loaded(sample, graph_config)

    def forbidden(*_args, **_kwargs):
        pytest.fail("查证工具调用了全图快照")

    with GraphStore(graph_config) as store:
        monkeypatch.setattr(store, "snapshot", forbidden)
        meta = store.dataset_meta(dataset)
        scoped = verify_index(graph_config["database_url"], meta["retrieval_index"], dataset)
        toolbox = GraphToolbox(store, scoped, meta["dataset_dir"], manifest=meta["manifest"])
        rows = toolbox.search_graph(["cache"])["items"]
        assert rows and any(re.fullmatch(r"(PR|Issue)#\d+", row["ref"]) for row in rows)
        inspected = toolbox.inspect_graph_entity(["PR#2", "Issue#1"])
        assert inspected["path_count"] > 0
        assert any(row.get("edges") for row in inspected["items"])
        assert toolbox.paths and toolbox.path_evidence
