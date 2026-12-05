"""Regressions for default search, checked without a provider or a live dataset."""

import json
import os
from pathlib import Path

import pytest

from historykg.llm.answer import render_context
from historykg.pipeline import query_config
from historykg.query import query
from historykg.query.history_evidence import (
    ancestry_fragments,
    decision_passages,
    historical_passages,
    search_intent,
    targeted_paths,
)
from historykg.query.service import prepare_query


def test_colloquial_release_and_membership_questions():
    assert search_intent("2.0.1 是哪天出的？") == "release"
    assert search_intent("2.2.0 何时上线？") == "release"
    assert search_intent("2.2.0 哪天发出来的？") == "release"
    assert search_intent("2.0.0rc2 算正式版还是预发布版？") == "release"
    assert search_intent("2.0.0rc2 是否是一个正式版？") == "release"
    assert search_intent("2.0.0rc2 是预发布还是正式版？") == "release"
    assert search_intent("PR #372 最早进了哪个正式版？") == "membership"
    # Regression cases from U6 and BL3 plus colloquial Chinese/English membership phrasing.
    assert (
        search_intent(
            "PR #373 最早进入哪个正式 GitHub Release？请说明其合并提交、版本标签核查结果与出处。"
        )
        == "membership"
    )
    assert (
        search_intent("PR #141 改了什么？是否包含在已冻结的最新正式版 1.9.0 中？请给出核对出处。")
        == "membership"
    )
    assert search_intent("PR #141 是否包含在 1.5 中？") == "membership"
    assert search_intent("1.5 正式版包含 PR #141 吗？") == "membership"
    assert (
        search_intent("PR #373 是否包含在 pallets/itsdangerous 的正式 GitHub Release 中？")
        == "membership"
    )
    assert search_intent("PR #373 有没有合进 2.2.0？") == "membership"
    assert search_intent("PR #373 收进哪个版本了？") == "membership"
    assert search_intent("2.2.0 包含 PR #373 吗？") == "membership"
    assert search_intent("2.2.0 里有没有 PR #373？") == "membership"
    assert search_intent("2.2.0 正式版里有没有合入 PR #373？") == "membership"
    assert search_intent("2.2.0 是否已包含 PR #373？") == "membership"
    assert search_intent("Which official GitHub release first shipped PR #373?") == "membership"
    assert search_intent("Is PR #141 contained in release 1.9.0?") == "membership"
    assert search_intent("Does release 2.2.0 include PR #373?") == "membership"
    assert search_intent("Is PR #373 in release 2.2.0?") == "membership"
    assert search_intent("Was PR #373 merged into 2.2.0?") == "membership"
    # Non-membership change/version edge cases must not false-positive into membership.
    assert search_intent("PR #372 改了什么？") == "change"
    assert search_intent("PR #408 为什么改发布流程？它实际改了哪个文件？") == "change"
    assert search_intent("PR #405 移除了哪个 Python 版本？") is None
    assert search_intent("PR #405 改了哪个 Python 版本支持？") == "change"
    assert search_intent("PR #405 进入了最低 Python 版本检查，改了哪些文件？") == "change"
    assert search_intent("PR #405 支持哪个版本的 Python？改了哪些文件？") == "change"
    assert search_intent("PR #405 升级到了 Neo4j 5.26.0，改了哪些文件？") == "change"
    assert search_intent("PR #152 随文档版本一起修改了什么？") == "change"
    assert search_intent("PR #152 在 Python 3.6 版本下包含什么改动？") == "change"
    assert search_intent("PR #10 提升了 3.5 倍性能，改了哪些文件？") == "change"
    assert search_intent("2.0.1 的实现和架构是怎样的？") is None
    assert search_intent("为什么 itsdangerous 在 2.2.0 中内置了 encrypted_payload 模块？") is None


def test_baseline_twelve_question_routes_unchanged():
    for number, expected in enumerate(ROUTES, start=1):
        record = json.loads((FINAL_RECORDS / "records" / f"live-B{number}.json").read_text())
        assert search_intent(record["question"]) == expected, f"Q{number} route drifted"


def test_membership_excludes_branch_tags_and_proves_earliest_official_release():
    tip_old, tip_new, merge_sha, branch_tip = "1" * 40, "2" * 40, "3" * 40, "4" * 40
    repo = "demo/library"
    rel_rows = [
        dict(
            tag_name="2.1.2",
            published_at="2022-03-24T17:00:00Z",
            draft=False,
            prerelease=False,
            html_url=f"https://github.com/{repo}/releases/tag/2.1.2",
        ),
        dict(
            tag_name="2.2.0",
            published_at="2024-04-16T21:46:38Z",
            draft=False,
            prerelease=False,
            html_url=f"https://github.com/{repo}/releases/tag/2.2.0",
        ),
    ]

    def git(args, stdout, idx):
        return source(
            "git_output",
            dict(command=args, returncode=0, stdout=stdout),
            f"https://github.com/{repo}",
            idx,
            args,
        )

    package = {
        "manifest": {"repo": repo},
        "entities": [
            {"id": "pr373", "type": "PullRequest", "key": 373, "properties": {"number": 373}},
            {"id": "c_merge", "type": "Commit", "key": merge_sha, "properties": {"sha": merge_sha}},
            {
                "id": "rel_branch",
                "type": "Release",
                "key": "2.1.x",
                "properties": {"tag": "2.1.x", "origin": "tag"},
            },
            {
                "id": "rel_220",
                "type": "Release",
                "key": "2.2.0",
                "properties": {"tag": "2.2.0", "origin": "release"},
            },
        ],
        "relations": [
            {"id": "r1", "type": "MergedAs", "from_id": "pr373", "to_id": "c_merge"},
            {"id": "r2", "type": "ReachableIn", "from_id": "c_merge", "to_id": "rel_branch"},
            {"id": "r3", "type": "ReachableIn", "from_id": "c_merge", "to_id": "rel_220"},
        ],
        "sources": [
            source("api_response", rel_rows, f"https://api.github.com/repos/{repo}/releases", 1),
            git(["git", "rev-parse", "--verify", "refs/tags/2.1.2^{commit}"], tip_old + "\n", 2),
            git(["git", "rev-parse", "--verify", "refs/tags/2.2.0^{commit}"], tip_new + "\n", 3),
            git(["git", "rev-parse", "--verify", "refs/tags/2.1.x^{commit}"], branch_tip + "\n", 4),
            git(["git", "rev-list", tip_old], tip_old + "\n", 5),
            git(["git", "rev-list", tip_new], tip_new + "\n" + merge_sha + "\n", 6),
            git(
                ["git", "show", "-s", "--format=%H%n%P%n%cI%n%B", tip_old],
                f"{tip_old}\n\n2022-03-24T16:00:00Z\nroot\n",
                7,
            ),
            git(
                [
                    "git",
                    "diff-tree",
                    "--no-commit-id",
                    "-r",
                    "-M",
                    "--name-status",
                    "-z",
                    merge_sha,
                ],
                "M\x00src/demo/core.py\x00",
                8,
            ),
        ],
    }
    q = "PR #373 最早进入哪个正式 GitHub Release？"
    intent = search_intent(q)
    assert intent == "membership"
    paths = targeted_paths(package, ["pr373"], intent, 3, 50)
    passages = historical_passages(package, q, intent, paths)
    titles = [p.get("title") or "" for p in passages]
    assert any("2.1.2 →" in t and "冻结历史不包含" in t for t in titles)
    assert any("2.2.0 →" in t and f"包含 {merge_sha}" in t for t in titles)
    assert all("2.1.x" not in t for t in titles)
    assert all(p.get("acquisition_source") != "git_diff_lookup" for p in passages)

    # Dual-intent question asking BOTH changed files and specific release membership must include
    # git diff-tree AND prioritize the asked release ahead of earlier releases.
    dual_q = "PR #373 改了哪些文件？是否包含在最新正式版 2.2.0 中？"
    assert search_intent(dual_q) == "membership"
    dual_passages = historical_passages(package, dual_q, "membership", paths)
    assert any(
        p.get("acquisition_source") == "git_diff_lookup" and "src/demo/core.py" in p["quote"]
        for p in dual_passages
    )
    dual_titles = [p.get("title") or "" for p in dual_passages]
    idx_220 = next(i for i, t in enumerate(dual_titles) if t.startswith("2.2.0 →"))
    idx_212 = next(i for i, t in enumerate(dual_titles) if t.startswith("2.1.2 →"))
    assert idx_220 < idx_212
    rendered = render_context(dual_passages, max_characters=12000)
    assert any("src/demo/core.py" in f["quote"] for f in rendered["fragments"])
    assert any("2.2.0 →" in (f.get("title") or "") for f in rendered["fragments"])


def test_dual_intent_membership_without_version_preserves_diff_boundary_and_latest():
    """With 15+ official releases and long bodies/diffs, unversioned dual-intent membership
    must keep git diff-tree, boundary (prev non-containing + earliest containing), and latest
    official release ancestry proofs inside the 12,000-character budget."""
    repo = "demo/manyrel"
    tags = [f"1.{i}.0" for i in range(15)]
    tips = [f"{i + 1:040x}" for i in range(15)]
    sha_mid = "a" * 40
    sha_latest = "b" * 40
    sha_unreleased = "c" * 40
    sha_earliest = "d" * 40

    def git_src(args, stdout, idx):
        return {
            "kind": "git_output",
            "text": json.dumps(
                {"command": args, "returncode": 0, "stdout": stdout},
                ensure_ascii=False,
                indent=2,
            ),
            "source_id": f"git-{idx}",
            "url": f"https://github.com/{repo}",
            "repo": repo,
            "git_metadata": {"command": args, "returncode": 0},
        }

    rel_rows = [
        {
            "tag_name": tag,
            "name": f"Release {tag}",
            "draft": False,
            "prerelease": False,
            "published_at": f"{2023 + (i // 12)}-{(i % 12) + 1:02d}-{(i + 1):02d}T12:00:00Z",
            "html_url": f"https://github.com/{repo}/releases/tag/{tag}",
            "body": f"Changelog for {tag}: " + ("item " * 25),
        }
        for i, tag in enumerate(tags)
    ]

    sources = [
        {
            "kind": "api_response",
            "text": json.dumps(rel_rows, ensure_ascii=False, indent=2),
            "source_id": "rel-api",
            "url": f"https://api.github.com/repos/{repo}/releases",
            "repo": repo,
            "git_metadata": None,
        }
    ]
    sid = 1
    for i, (tag, tip) in enumerate(zip(tags, tips, strict=True)):
        sources.append(
            git_src(
                ["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}"],
                tip + "\n",
                sid,
            )
        )
        sid += 1
        walk_shas = [tip, sha_earliest]
        if i >= 10:
            walk_shas.append(sha_mid)
        if i >= 14:
            walk_shas.append(sha_latest)
        sources.append(git_src(["git", "rev-list", tip], "\n".join(walk_shas) + "\n", sid))
        sid += 1
        for commit_sha in walk_shas:
            sources.append(
                git_src(
                    ["git", "show", "-s", "--format=%H%n%P%n%cI%n%B", commit_sha],
                    f"{commit_sha}\n\n2023-01-01T00:00:00Z\nmsg\n",
                    sid,
                )
            )
            sid += 1

    pr_specs = [
        (141, sha_mid, "src/manyrel/mid_feature.py"),
        (142, sha_latest, "src/manyrel/latest_feature.py"),
        (143, sha_unreleased, "src/manyrel/unreleased_feature.py"),
        (144, sha_earliest, "src/manyrel/earliest_feature.py"),
        (145, None, None),
    ]
    entities = [
        {"id": "iss99", "type": "Issue", "key": 99, "properties": {"number": 99}},
    ]
    relations = [
        {"id": "r_close_99", "type": "Closes", "from_id": "pr141", "to_id": "iss99"},
    ]
    sources.append(
        {
            "kind": "issue_body",
            "text": "Detailed issue description. " * 90,
            "source_id": "iss-99-body",
            "url": f"https://github.com/{repo}/issues/99",
            "title": "Issue 99 tracking mid_feature",
            "repo": repo,
            "git_metadata": None,
        }
    )
    for pr_num, sha, changed_file in pr_specs:
        pr_id = f"pr{pr_num}"
        entities.append(
            {"id": pr_id, "type": "PullRequest", "key": pr_num, "properties": {"number": pr_num}}
        )
        sources.append(
            {
                "kind": "pr_body",
                "text": f"Long PR #{pr_num} body context. " * 80,
                "source_id": f"pr-{pr_num}-body",
                "url": f"https://github.com/{repo}/pull/{pr_num}",
                "title": f"PR {pr_num}",
                "repo": repo,
                "git_metadata": None,
            }
        )
        sources.append(
            {
                "kind": "api_response",
                "text": json.dumps(
                    {
                        "number": pr_num,
                        "merge_commit_sha": sha,
                        "merged": sha is not None,
                        "merged_at": "2024-01-01T00:00:00Z" if sha else None,
                    },
                    indent=2,
                ),
                "source_id": f"pr-{pr_num}-api",
                "url": f"https://api.github.com/repos/{repo}/pulls/{pr_num}",
                "repo": repo,
                "git_metadata": None,
            }
        )
        if sha:
            cid = f"c_{pr_num}"
            entities.append({"id": cid, "type": "Commit", "key": sha, "properties": {"sha": sha}})
            relations.append(
                {"id": f"r_m_{pr_num}", "type": "MergedAs", "from_id": pr_id, "to_id": cid}
            )
            diff_lines = [f"M\x00{changed_file}\x00"] + [
                f"M\x00tests/test_case_{k:02d}.py\x00" for k in range(35)
            ]
            sources.append(
                git_src(
                    [
                        "git",
                        "diff-tree",
                        "--no-commit-id",
                        "-r",
                        "-M",
                        "--name-status",
                        "-z",
                        sha,
                    ],
                    "".join(diff_lines),
                    sid,
                )
            )
            sid += 1

    package = {
        "manifest": {"repo": repo},
        "entities": entities,
        "relations": relations,
        "sources": sources,
    }

    def run_case(seed_id, question, *, expect_truncation=True):
        assert search_intent(question) == "membership"
        paths = targeted_paths(package, [seed_id], "membership", 3, 50)
        frags = historical_passages(package, question, "membership", paths)
        rendered = render_context(frags, max_characters=12000)
        assert rendered["characters"] <= 12000
        if expect_truncation:
            assert rendered["gaps"], "Expected 15-release fixture to exceed 12,000-char budget"
        return rendered["fragments"]

    # 1. Middle boundary (1.9.0 not containing -> 1.10.0 earliest containing) + latest 1.14.0
    vis1 = run_case("pr141", "PR #141 改了什么？最早进入哪个正式版？")
    t1 = [f.get("title") or "" for f in vis1]
    assert any("src/manyrel/mid_feature.py" in f["quote"] for f in vis1[:4])
    assert any(t.startswith("1.9.0 →") and "冻结历史不包含" in t for t in t1[:10])
    assert any(t.startswith("1.10.0 →") and f"包含 {sha_mid}" in t for t in t1[:10])
    assert any(t.startswith("1.14.0 →") and f"包含 {sha_mid}" in t for t in t1[:10])

    # 2. Entered only the latest (15th) release 1.14.0 (prev non-containing = 1.13.0)
    vis2 = run_case("pr142", "PR #142 改了哪些文件？最早进了哪个正式版？")
    t2 = [f.get("title") or "" for f in vis2]
    assert any("src/manyrel/latest_feature.py" in f["quote"] for f in vis2[:4])
    assert any(t.startswith("1.13.0 →") and "冻结历史不包含" in t for t in t2[:8])
    assert any(t.startswith("1.14.0 →") and f"包含 {sha_latest}" in t for t in t2[:8])

    # 3. Unreleased commit (not in any of the 15 official releases)
    vis3 = run_case("pr143", "PR #143 改了什么？有没有进入正式版？")
    t3 = [f.get("title") or "" for f in vis3]
    assert any("src/manyrel/unreleased_feature.py" in f["quote"] for f in vis3[:4])
    assert any(t.startswith("1.14.0 →") and "冻结历史不包含" in t for t in t3[:6])

    # 4. Contained since earliest release 1.0.0 (no predecessor negative) + latest 1.14.0
    vis4 = run_case("pr144", "PR #144 改了什么？最早进入哪个正式版？")
    t4 = [f.get("title") or "" for f in vis4]
    assert any("src/manyrel/earliest_feature.py" in f["quote"] for f in vis4[:4])
    assert any(t.startswith("1.0.0 →") and f"包含 {sha_earliest}" in t for t in t4[:8])
    assert any(t.startswith("1.14.0 →") and f"包含 {sha_earliest}" in t for t in t4[:8])

    # 5. Unmerged PR (no commit) still retains PR API and latest release 1.14.0 metadata
    vis5 = run_case(
        "pr145", "PR #145 合并了吗？有没有随正式版发布？", expect_truncation=False
    )
    assert any('"merged": false' in f["quote"] for f in vis5[:3])
    assert any((f.get("title") or "").startswith("1.14.0 ·") for f in vis5[:4])

    # 6. Issue -> PR linked long secondary body cannot crowd out diff or boundary proofs
    vis6 = run_case("iss99", "Issue #99 改了什么？最早进入哪个正式版？")
    t6 = [f.get("title") or "" for f in vis6]
    assert any("src/manyrel/mid_feature.py" in f["quote"] for f in vis6[:4])
    assert any(t.startswith("1.9.0 →") and "冻结历史不包含" in t for t in t6[:10])
    assert any(t.startswith("1.10.0 →") and f"包含 {sha_mid}" in t for t in t6[:10])
    assert any(t.startswith("1.14.0 →") and f"包含 {sha_mid}" in t for t in t6[:10])

    # 7. Natural Chinese/English dual-intent phrasing + non-release version guard
    vis7 = run_case("pr141", "PR #141 要求 Python 1.0.0 以上，修复了什么？最早进入哪个正式版？")
    t7 = [f.get("title") or "" for f in vis7]
    assert any("src/manyrel/mid_feature.py" in f["quote"] for f in vis7[:4])
    idx_190 = next(i for i, t in enumerate(t7) if t.startswith("1.9.0 →"))
    assert all(not t.startswith("1.0.0 →") for t in t7[:idx_190])
    assert search_intent("Python 1.0.0 正式版发布了吗？") is None

    vis8 = run_case("pr141", "What did PR #141 fix and which official release first shipped it?")
    assert any("src/manyrel/mid_feature.py" in f["quote"] for f in vis8[:4])


def test_dual_intent_membership_multi_commit_and_large_diff_tail():
    """Multi-commit Issue/PR membership with 15 releases and 30+ docs files before src/tests
    must retain src/tests diff entries plus per-commit boundary & latest ancestry proofs."""
    repo = "demo/multicomm"
    tags = [f"1.{i}.0" for i in range(15)]
    tips = [f"{i + 1:040x}" for i in range(15)]
    shas = ["1" * 40, "2" * 40, "3" * 40]
    enter_idx = [3, 8, 12]

    def git_src(args, stdout, idx):
        return {
            "kind": "git_output",
            "text": json.dumps(
                {"command": args, "returncode": 0, "stdout": stdout},
                ensure_ascii=False,
                indent=2,
            ),
            "source_id": f"mgit-{idx}",
            "url": f"https://github.com/{repo}",
            "repo": repo,
            "git_metadata": {"command": args, "returncode": 0},
        }

    rel_rows = [
        {
            "tag_name": tag,
            "name": f"Release {tag}",
            "draft": False,
            "prerelease": False,
            "published_at": f"{2023 + (i // 12)}-{(i % 12) + 1:02d}-{(i + 1):02d}T12:00:00Z",
            "html_url": f"https://github.com/{repo}/releases/tag/{tag}",
            "body": f"Changelog for {tag}: " + ("entry " * 25),
        }
        for i, tag in enumerate(tags)
    ]
    sources = [
        {
            "kind": "api_response",
            "text": json.dumps(rel_rows, ensure_ascii=False, indent=2),
            "source_id": "mrel-api",
            "url": f"https://api.github.com/repos/{repo}/releases",
            "repo": repo,
            "git_metadata": None,
        }
    ]
    sid = 1
    for i, (tag, tip) in enumerate(zip(tags, tips, strict=True)):
        sources.append(
            git_src(
                ["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}"],
                tip + "\n",
                sid,
            )
        )
        sid += 1
        walk = [tip] + [s for s, ei in zip(shas, enter_idx, strict=True) if i >= ei]
        sources.append(git_src(["git", "rev-list", tip], "\n".join(walk) + "\n", sid))
        sid += 1
        for h in walk:
            sources.append(
                git_src(
                    ["git", "show", "-s", "--format=%H%n%P%n%cI%n%B", h],
                    f"{h}\n\n2023-01-01T00:00:00Z\nmsg\n",
                    sid,
                )
            )
            sid += 1

    entities = [{"id": "iss1", "type": "Issue", "key": 1, "properties": {"number": 1}}]
    relations = []
    sources.append(
        {
            "kind": "issue_body",
            "text": "Detailed multi-PR issue background.\n" * 60,
            "source_id": "miss-1-body",
            "url": f"https://github.com/{repo}/issues/1",
            "title": "Issue 1",
            "repo": repo,
            "git_metadata": None,
        }
    )
    for k, sha in enumerate(shas, start=10):
        pid, cid = f"pr{k}", f"c{k}"
        entities.extend(
            [
                {"id": pid, "type": "PullRequest", "key": k, "properties": {"number": k}},
                {"id": cid, "type": "Commit", "key": sha, "properties": {"sha": sha}},
            ]
        )
        relations.extend(
            [
                {"id": f"rc{k}", "type": "Closes", "from_id": pid, "to_id": "iss1"},
                {"id": f"rm{k}", "type": "MergedAs", "from_id": pid, "to_id": cid},
            ]
        )
        sources.append(
            {
                "kind": "pr_body",
                "text": f"Long PR #{k} discussion text.\n" * 80,
                "source_id": f"mpr-{k}-body",
                "url": f"https://github.com/{repo}/pull/{k}",
                "title": f"PR {k}",
                "repo": repo,
                "git_metadata": None,
            }
        )
        sources.append(
            {
                "kind": "api_response",
                "text": json.dumps(
                    {
                        "number": k,
                        "merge_commit_sha": sha,
                        "merged": True,
                        "merged_at": "2024-01-01T00:00:00Z",
                    },
                    indent=2,
                ),
                "source_id": f"mpr-{k}-api",
                "url": f"https://api.github.com/repos/{repo}/pulls/{k}",
                "repo": repo,
                "git_metadata": None,
            }
        )
        # 30 docs entries alphabetically ahead of src/ and tests/ to force diff tail truncation
        diff = "".join(
            [f"M\x00docs/guide_{j:02d}.rst\x00" for j in range(30)]
            + [f"M\x00src/multicomm/mod_{k}.py\x00", f"M\x00tests/test_{k}.py\x00"]
        )
        sources.append(
            git_src(
                ["git", "diff-tree", "--no-commit-id", "-r", "-M", "--name-status", "-z", sha],
                diff,
                sid,
            )
        )
        sid += 1

    pkg = {
        "manifest": {"repo": repo},
        "entities": entities,
        "relations": relations,
        "sources": sources,
    }
    for seed_ids, question in [
        (["iss1"], "Issue #1 改了什么？最早进入哪个正式版？"),
        (["pr10", "pr11", "pr12"], "PR #10、PR #11、PR #12 分别实现了什么？最早进入哪个正式版？"),
    ]:
        assert search_intent(question) == "membership"
        paths = targeted_paths(pkg, seed_ids, "membership", 3, 50)
        frags = historical_passages(pkg, question, "membership", paths)
        rendered = render_context(frags, max_characters=12000)
        assert rendered["characters"] <= 12000 and rendered["gaps"]
        vis = rendered["fragments"]
        titles = [f.get("title") or "" for f in vis]
        quotes = "\n".join(f["quote"] for f in vis)
        for idx_s, (sha, ei) in enumerate(zip(shas, enter_idx, strict=True)):
            k = 10 + idx_s
            assert f"src/multicomm/mod_{k}.py" in quotes
            assert f"tests/test_{k}.py" in quotes
            assert any(
                t.startswith(f"1.{ei - 1}.0 →") and "冻结历史不包含" in t and sha in t
                for t in titles
            )
            assert any(t.startswith(f"1.{ei}.0 →") and f"包含 {sha}" in t for t in titles)
            assert any(t.startswith("1.14.0 →") and f"包含 {sha}" in t for t in titles)


def source(kind, data, url, index, command=None):
    return dict(
        kind=kind,
        text=json.dumps(data, ensure_ascii=False, indent=2),
        source_id=str(index),
        url=url,
        repo="demo/library",
        git_metadata={"command": command, "returncode": 0} if command else None,
    )


def test_default_release_reads_the_right_object_within_budget():
    url = "https://api.github.com/repos/demo/library/releases"
    rows = [
        dict(
            tag_name=tag,
            published_at="2020-01-02T00:00:00Z",
            draft=False,
            prerelease=False,
            body="long body " * 4000,
            html_url=f"https://github.com/demo/library/releases/tag/{tag}",
        )
        for tag in ["3.0.0", "3.0.1"]
    ]
    s = source("api_response", rows, url, 1)
    q = "请核实 3.0.1 正式版的发布日期"
    assert search_intent(q) == "release"
    context = historical_passages(
        {"manifest": {"repo": "demo/library"}, "sources": [s], "entities": []}, q, "release", []
    )
    final = render_context(context)
    assert final["characters"] <= 12000 and len(final["fragments"]) == 1
    f = final["fragments"][0]
    assert "3.0.1" in f["quote"] and "published_at" in f["quote"]
    assert f["quote"] == s["text"][f["start"] : f["end"]]


def test_issue_follows_recorded_claim_then_merge_and_change():
    def edge(kind, a, b):
        return dict(type=kind, from_id=a, to_id=b, id=f"{a}-{b}")

    package = {
        "entities": [
            dict(id=k, type=t)
            for k, t in [("i", "Issue"), ("p", "PullRequest"), ("c", "Commit"), ("f", "File")]
        ],
        "relations": [
            edge("Touches", "c", "f"),
            edge("MergedAs", "p", "c"),
            edge("ClaimsToClose", "p", "i"),
        ],
    }
    paths = targeted_paths(package, ["i"], "change", 3, 50)
    assert [p["entity_ids"] for p in paths] == [["i", "p"], ["i", "p", "c"], ["i", "p", "c", "f"]]
    assert paths[-1]["relation_ids"] == ["p-i", "p-c", "c-f"]
    assert len(targeted_paths(package, ["i"], "change", 1, 50)) == 1


def test_membership_checks_one_tag_at_a_time_and_marks_incomplete_history():
    tip, parent, other = "a" * 40, "b" * 40, "c" * 40
    cmd1 = ["git", "rev-parse", "--verify", "refs/tags/3.0^{commit}"]
    cmd2 = ["git", "rev-list", tip]

    def git(args, stdout, i):
        return source(
            "git_output",
            dict(command=args, returncode=0, stdout=stdout),
            "https://github.com/demo/library",
            i,
            args,
        )

    rows = [git(cmd1, tip + "\n", 1), git(cmd2, tip + "\n" + parent + "\n", 2)]
    releases = [({"tag_name": "3.0"},)]
    (hit,) = ancestry_fragments(rows, releases, parent)
    assert hit["quote"] == parent and "包含" in hit["title"]
    (missing,) = ancestry_fragments(rows, releases, other)
    assert "完整性未确认" in missing["title"]
    combined = git(["git", "rev-list", tip, other], tip + "\n" + other + "\n", 3)
    assert not list(ancestry_fragments([rows[0], combined], releases, other))


def test_numbered_claim_uses_original_offsets_and_rejects_unknown_passages():
    import pytest

    from historykg.llm.answer import PassageClaim, cited_spans

    text = {"source_id": "s", "start": 220, "end": 224, "quote": "abcd"}
    claim = PassageClaim(text="facts", passages=[1, 1])
    assert list(cited_spans(claim, [text])) == [(220, "abcd", text)]
    for index in (0, -1, 2):
        with pytest.raises(ValueError, match="片段编号"):
            list(cited_spans(PassageClaim(text="facts", passages=[index]), [text]))


def test_issue_number_directly_followed_by_chinese():
    from historykg.query.retrieval import resolve_seeds

    package = {
        "entities": [{"id": "i", "type": "Issue", "key": 12, "properties": {}}],
        "manifest": {"repo": "demo/library"},
    }
    seeds, _ = resolve_seeds("Issue #12为什么提出修改？", package, [])
    assert seeds == ["i"]


def test_missing_release_reads_the_frozen_official_list():
    url = "https://api.github.com/repos/demo/library/releases"
    rows = [dict(tag_name=tag, published_at="2020-01-02T00:00:00Z",
                 draft=False, prerelease=tag.endswith("rc1")) for tag in ("3.0.0", "3.0.0rc1")]
    package = {"manifest": {"repo": "demo/library"}, "entities": [],
               "sources": [source("api_response", rows, url, 1)]}
    (found,) = historical_passages(package, "v3.0.0rc1 哪天出的？", "release", [])
    assert "prerelease=True" in found["title"]
    (missing,) = historical_passages(package, "3.0.1 何时发布？", "release", [])
    assert "共 1 条，结论限于该清单" in missing["title"] and "3.0.0rc1" not in missing["title"]
    assert missing["url"] == url


def test_named_methods_use_the_matching_frozen_python_snapshot():
    base = "https://github.com/demo/library/blob/"
    sha, other = "a" * 40, "b" * 40
    body = (
        "class Example:\n    def load(self):\n        return self.read('示例')\n\n"
        "class Unrelated:\n    def load(self):\n        return None\n"
    )
    package = {
        "manifest": {"repo": "demo/library"}, "entities": [],
        "sources": [
            source("api_response", {"object": {"sha": sha}},
                   "https://api.github.com/repos/demo/library/git/ref/heads/main", 1),
            dict(source("code", {}, f"{base}{other}/src/example.py", 2), text="intentionally old"),
            dict(source("code", {}, f"{base}{sha}/src/example.py", 3), text=body),
        ],
    }
    question = "src/example.py 中的 Example.load 做了什么？"
    assert search_intent(question) == "code"
    (item,) = historical_passages(package, question, "code", [])
    assert item["source_id"] == "3"
    assert item["quote"] == body[item["start"]:item["end"]]
    assert "'示例'" in item["quote"] and "Unrelated" not in item["quote"]
    assert item["detail_url"].endswith("src/example.py#L2-L3")


FINAL_RECORDS = Path(__file__).resolve().parents[1] / "evaluation/itsdangerous-final-20261121"
ROUTES = (
    "release release change change change change membership "
    "membership code code membership release"
).split()
TAGS = ("2.0.0", "2.0.1", "2.1.0", "2.1.1", "2.1.2", "2.2.0")
CASES = (
    "为什么改用标准库 JSON？早期有没有拒绝过类似提议，最终由哪个 PR 合并落地并改了哪些文件？",
    "项目历史上有哪些被拒绝的特性提案及理由？",
    "为什么移除了 simplejson？",
)


@pytest.fixture(scope="module")
def frozen_regression(tmp_path_factory):
    path = os.environ.get("HISTORYKG_REGRESSION_CONFIG")
    if not path:
        pytest.skip("Requires the isolated frozen Neo4j and SQLite regression instance")
    project = json.loads(Path(path).read_text())
    dataset = Path(project["dataset_dir"])
    output_root = Path(
        project.get("query_output_root") or tmp_path_factory.mktemp("test-queries")
    )
    cfg = {**query_config(project), "query_output_root": output_root}
    return json.loads((dataset / "manifest.json").read_text())["dataset_id"], cfg


def _prepared(env, question, arm):
    dataset_id, cfg = env
    prepared = prepare_query(
        dict(dataset_id=dataset_id, question=question, kind="search"),
        config={**cfg, "system": arm},
    )
    visible = render_context(prepared["candidates"], max_characters=12000)["fragments"]
    for part in visible:
        text = prepared["source_by_id"][part["source_id"]]["text"]
        assert text[part["start"]:part["end"]] == part["quote"]
    return prepared, visible


@pytest.mark.parametrize(("arm", "number"), [(a, n) for a in "AB" for n in range(1, 13)],
                         ids=[f"{a}-Q{n:02d}" for a in "AB" for n in range(1, 13)])
def test_twelve_questions_offline_regression(frozen_regression, arm, number):
    record = json.loads((FINAL_RECORDS / "records" / f"live-{arm}{number}.json").read_text())
    prepared, visible = _prepared(frozen_regression, record["question"], arm)
    assert prepared["search_intent"] == ROUTES[number - 1] and visible
    quotes = "\n".join(row["quote"] for row in visible)
    if number == 2:
        assert '"prerelease": true' in quotes and "2021-04-16T14:54:13Z" in quotes
    if number == 3:
        assert any(row["url"].endswith("/pull/408") for row in visible)
        assert "b0410878" in quotes
        if arm == "B":
            assert ".github/workflows/publish.yaml" in quotes
    if number == 8:
        assert "4f269f6f" in quotes and '"tag_name": "2.2.0"' in quotes
        if arm == "B":
            for tag in TAGS:
                assert any((f.get("title") or "").startswith(f"{tag} → ")
                           and "冻结历史不包含" in f["title"] and "rev-list" in f["quote"]
                           for f in visible)
    if number == 9:
        assert all(s in quotes for s in ("def dumps(", "def loads(", ".sign(", ".unsign("))
    if number == 12:
        assert all(f'"tag_name": "{tag}"' in quotes for tag in TAGS)
        assert all(row["url"].startswith("https://api.github.com/repos/pallets/itsdangerous/releases")
                   for row in visible)
    if number == 5 and arm == "A":
        assert any(row["url"].endswith("/issues/146") for row in visible)
        assert any(row["url"].endswith("/pull/152") for row in visible)
    for old in record["evidence"]:
        # Q3 and Q8 deliberately changed from the old routing;
        # A-Q05 replaced Dependabot noise with PR #152.
        if number in {3, 8} or (number == 5 and arm == "A"):
            continue
        assert any(row["source_id"] == old["source_id"] and
                   row["start"] <= old["start"] < old["end"] <= row["end"] for row in visible)


def test_dual_intent_membership_offline_regression(frozen_regression):
    """Verify U6 and unversioned dual-intent membership end-to-end on frozen ItsDangerous."""
    p_u6, vis_u6 = _prepared(
        frozen_regression,
        "PR #373 改了什么？最早进入哪个正式 GitHub Release？",
        "B",
    )
    assert p_u6["search_intent"] == "membership"
    titles_u6 = [f.get("title") or "" for f in vis_u6]
    assert any("src/itsdangerous/" in f["quote"] for f in vis_u6[:4])
    assert any(t.startswith("2.1.2 →") and "冻结历史不包含" in t for t in titles_u6[:8])
    assert any(
        t.startswith("2.2.0 →") and "包含 bc88e945" in t for t in titles_u6[:8]
    ) or any(
        (f.get("title") or "").startswith("冻结正式版逐一核对")
        and "最早正式版：2.2.0" in f["quote"]
        and "包含 bc88e945" in f["quote"]
        for f in vis_u6[:8]
    )

    p_unrel, vis_unrel = _prepared(
        frozen_regression,
        "PR #408 改了什么？有没有进入正式版？",
        "B",
    )
    assert p_unrel["search_intent"] == "membership"
    titles_unrel = [f.get("title") or "" for f in vis_unrel]
    assert any(".github/workflows/publish.yaml" in f["quote"] for f in vis_unrel[:4])
    assert any(t.startswith("2.2.0 →") and "冻结历史不包含" in t for t in titles_unrel[:6])

    # Large-diff PR #369 (1,389-char diff-tree JSON): must preserve tail src/ & tests/ files
    # together with 2.1.2/2.2.0 boundary proofs.
    p_big, vis_big = _prepared(
        frozen_regression,
        "PR #369 实现了什么？最早进入哪个正式版？",
        "B",
    )
    assert p_big["search_intent"] == "membership"
    quotes_big = "\n".join(f["quote"] for f in vis_big[:4])
    titles_big = [f.get("title") or "" for f in vis_big]
    assert "src/itsdangerous/timed.py" in quotes_big
    assert "tests/test_itsdangerous/test_serializer.py" in quotes_big
    assert any(t.startswith("2.1.2 →") and "冻结历史不包含" in t for t in titles_big[:8])
    assert any(
        t.startswith("2.2.0 →") and "包含 05c805fc" in t for t in titles_big[:8]
    ) or any(
        (f.get("title") or "").startswith("冻结正式版逐一核对")
        and "最早正式版：2.2.0" in f["quote"]
        and "包含 05c805fc" in f["quote"]
        for f in vis_big[:8]
    )


def test_prerelease_end_to_end_citations_from_query_entry(frozen_regression):
    from historykg.ids import evidence_id

    def answerer(**kwargs):
        assert kwargs["config"]["citation_style"] == "passage_numbers"
        context = render_context(kwargs["context"])
        part = next(row for row in context["fragments"] if '"prerelease": true' in row["quote"])
        assert "2021-04-16T14:54:13Z" in part["quote"]
        eid = evidence_id(
            kwargs["repo"], part["source_id"], part["start"], part["end"], part["quote"]
        )
        return dict(status="ok", evidence=[{**part, "dataset_id": kwargs["dataset_id"],
                                            "evidence_id": eid}],
                    claims=[dict(text="候选版", evidence_ids=[eid]),
                            dict(text="发布日期 2021-04-16", evidence_ids=[eid])],
                    context=context)

    dataset, cfg = frozen_regression
    for question in ("2.0.0rc2 是正式版还是候选版？",
                     "2.0.0rc2 是正式版还是候选版？它在 GitHub 哪天发布？请附出处。"):
        res = query(dict(dataset_id=dataset, question=question),
                    config={**cfg, "system": "B", "answerer": answerer}).model_dump()
        assert res["status"] == "ok" and len(res["claims"]) == 2
        cited = {eid for claim in res["claims"] for eid in claim["evidence_ids"]}
        assert any(
            e["evidence_id"] in cited
            and '"prerelease": true' in e["quote"]
            and "2021-04-16T14:54:13Z" in e["quote"]
            and e.get("detail_url", "").endswith("/releases/tag/2.0.0rc2")
            for e in res["evidence"]
        )
    assert search_intent("2.1.0 正式版为什么这样改？") is None


def test_freeform_evidence_only_returns_originals_without_calling_model(frozen_regression):
    def unexpected_answerer(**kwargs):
        pytest.fail("Local evidence lookup must never call a model")

    dataset, cfg = frozen_regression
    question = "PR #373 的合并提交首度随哪个正式 GitHub Release 发出？"
    request = dict(dataset_id=dataset, question=question, filters={"answer_mode": "evidence"})
    result = query(request, config={**cfg, "answerer": unexpected_answerer}).model_dump()
    original_ids = set(result["lookup_evidence_ids"])
    fragments = [item for item in result["evidence"] if item["evidence_id"] in original_ids]
    assert result["status"] == "ok"
    assert result["claims"] == []
    assert result["paths"]
    assert "answer_ms" not in result["timings_ms"]
    assert any("2.2.0" in item["context_note"] and "bc88e945" in item["quote"]
               for item in fragments if item.get("context_note"))


def test_unmerged_pr_lookup_preserves_official_lifecycle_state(frozen_regression):
    _, visible = _prepared(
        frozen_regression, "PR #361 有没有合并，算是随某次正式版发布了吗？", "B"
    )
    official = [v["quote"] for v in visible if v["url"].endswith("/pulls/361")]
    assert any('"merged": false' in quote for quote in official)
    assert any('"state": "closed"' in quote for quote in official)


def test_decision_distinguishes_rejected_and_accepted_with_execution_chain(frozen_regression):
    from app.visuals import chain_chart, chain_rows

    p, visible = _prepared(frozen_regression, CASES[0], "B")
    assert p["search_intent"] == "decision"
    by_url = {row["url"]: row["quote"] for row in visible}
    github = "https://github.com/pallets/itsdangerous"
    api = "https://api.github.com/repos/pallets/itsdangerous"
    assert '"merged": false' in by_url[api + "/pulls/63"]
    assert '"merged_at": null' in by_url[api + "/pulls/63"]
    assert '"merged": true' in by_url[api + "/pulls/152"]
    assert any(url.startswith(github + "/pull/63#") for url in by_url)
    assert github + "/issues/146" in by_url and github + "/pull/152" in by_url
    difference = next(
        row["quote"]
        for row in p["candidates"]
        if row.get("acquisition_source") == "git_diff_lookup" and "981ade6e" in row["quote"]
    )
    assert all(name in difference for name in (
        "CHANGES.rst", "docs/serializer.rst", "__init__.py", "_json.py", "jws.py", "serializer.py"
    ))
    decision_paths = [path for path in p["paths"] if path["entity_ids"][0].startswith("Decision:")]
    assert decision_paths
    assert all(
        len(chain_rows(path)[1]) == len(path["relation_ids"]) and chain_chart(path) is not None
        for path in decision_paths
    )


@pytest.mark.parametrize("question", ["为什么移除了 GraphQL？", "为什么移除了 OAuth token 认证？"])
def test_decision_gap_both_zero_hit_and_common_word_counterexamples(frozen_regression, question):
    p, _ = _prepared(frozen_regression, question, "B")
    assert p["retrieval_notices"]
    assert all(not n.startswith("Decision:") for path in p["paths"] for n in path["entity_ids"])
    def answerer(**kwargs):
        assert kwargs["config"]["retrieval_notices"] == p["retrieval_notices"]
        return dict(status="empty", evidence=[], claims=[], gaps=["没有找到该移除事件的原文证据"])
    dataset, cfg = frozen_regression
    result = query(dict(dataset_id=dataset, question=question),
                   config={**cfg, "system": "B", "answerer": answerer})
    assert result.status == "empty" and not result.claims
    assert all(notice in result.gaps for notice in p["retrieval_notices"])
    if p["candidates"]:
        assert "没有找到该移除事件的原文证据" in result.gaps


def test_no_repo_specific_hardcoding_in_historykg():
    from pathlib import Path

    pkg = Path(__file__).resolve().parents[1] / "historykg"
    hits = [
        str(p)
        for p in pkg.rglob("*.py")
        if "simplejson" in p.read_text(encoding="utf-8")
    ]
    assert not hits, f"Found repo-specific literal in: {hits}"


def test_general_decision_paths_idf_and_1hop_expansion():
    from historykg.ids import entity_id
    from historykg.query.history_evidence import decision_paths

    repo = "example/synth"
    issue_id = entity_id("Issue", repo, 15)
    pr_id = entity_id("PullRequest", repo, 20)
    commit_id = entity_id("Commit", repo, "a" * 40)
    file_id = entity_id("File", repo, "a" * 40, "synth/codec.py")
    d1 = "Decision:" + "1" * 32
    d2 = "Decision:" + "2" * 32
    pkg = {
        "entities": [
            {
                "id": issue_id,
                "type": "Issue",
                "properties": {"number": 15, "title": "Drop msgpack fallback"},
            },
            {
                "id": pr_id,
                "type": "PullRequest",
                "properties": {"number": 20, "title": "Remove msgpack shim"},
            },
            {"id": commit_id, "type": "Commit", "properties": {"sha": "a" * 40}},
            {
                "id": file_id,
                "type": "File",
                "properties": {"path": "synth/codec.py", "commit_sha": "a" * 40},
            },
            {
                "id": d1, "type": "Decision",
                "properties": {
                    "subject_id": issue_id, "status": "proposed", "action": "remove",
                    "statement": "Propose dropping msgpack legacy serializer.",
                    "rationale": "Maintainers want fewer optional dependencies.",
                    "rationale_status": "stated", "statement_evidence_ids": ["e1"],
                },
            },
            {
                "id": d2, "type": "Decision",
                "properties": {
                    "subject_id": pr_id, "status": "accepted", "action": "remove",
                    "statement": "Remove serializer codec shim in release 2.0.",
                    "rationale": "Matches maintainer plan.",
                    "rationale_status": "stated", "statement_evidence_ids": ["e2"],
                },
            },
        ],
        "relations": [
            {
                "id": "r_close",
                "type": "Closes",
                "from_id": pr_id,
                "to_id": issue_id,
                "evidence_ids": ["e2"],
            },
            {
                "id": "r_merge",
                "type": "MergedAs",
                "from_id": pr_id,
                "to_id": commit_id,
                "evidence_ids": ["e2"],
            },
            {
                "id": "r_touch",
                "type": "Touches",
                "from_id": commit_id,
                "to_id": file_id,
                "evidence_ids": ["e2"],
            },
            {
                "id": "r_a1",
                "type": "ABOUT",
                "from_id": d1,
                "to_id": issue_id,
                "evidence_ids": ["e1"],
            },
            {
                "id": "r_a2",
                "type": "ABOUT",
                "from_id": d2,
                "to_id": pr_id,
                "evidence_ids": ["e2"],
            },
        ],
        "evidence": [
            {"evidence_id": "e1", "source_id": "s1"},
            {"evidence_id": "e2", "source_id": "s2"},
        ],
        "sources": [
            {"source_id": "s1", "occurred_at": "2020-01-01T00:00:00Z"},
            {"source_id": "s2", "occurred_at": "2020-02-01T00:00:00Z"},
        ],
    }
    no_change = decision_paths(pkg, "Why drop msgpack?", include_change_paths=False)
    node_ids = {eid for p in no_change for eid in p["entity_ids"]}
    assert d1 in node_ids and d2 in node_ids
    assert file_id not in node_ids
    with_change = decision_paths(pkg, "Why drop msgpack?", include_change_paths=True)
    assert file_id in {eid for p in with_change for eid in p["entity_ids"]}


def test_graphql_closes_collection_validation_and_answer(tmp_path, monkeypatch):
    # Mutation must be rejected even on https://api.github.com/graphql
    from contextlib import nullcontext
    from types import SimpleNamespace

    from historykg import collector
    from historykg.contracts import SourceDocument_v1
    from historykg.graph.store import read_package
    from historykg.ids import entity_id
    from historykg.ingest.capture import finalize_relations, map_capture
    from historykg.io import make_source, read_json, read_jsonl, validate_dataset, write_manifest

    with pytest.raises(ValueError, match="GraphQL"):
        SourceDocument_v1.model_validate(
            make_source(
                dataset_id="d1", repo="example/toy", kind="api_response",
                url="https://api.github.com/graphql", origin_key="gql:bad",
                text='[{"number": 1}]', retrieved_at="2026-11-26T00:00:00Z",
                api_metadata={
                    "endpoint": "https://api.github.com/graphql",
                    "method": "POST",
                    "params": {"query": "mutation { closeIssue }"},
                    "response_status": 200,
                },
            )
        )

    gql_body = {
        "data": {
            "repository": {
                "i6": {"__typename": "Issue", "number": 6, "closed": True},
                "i7": {
                    "__typename": "Issue",
                    "number": 7,
                    "closed": True,
                    "closedAt": "2024-03-01T10:00:00Z",
                    "repository": {"nameWithOwner": "example/toy"},
                    "closedByPullRequestsReferences": {
                        "nodes": [
                            {
                                "__typename": "PullRequest",
                                "number": 8,
                                "merged": True,
                                "mergedAt": "2024-03-01T10:00:00Z",
                                "repository": {"nameWithOwner": "example/toy"},
                            }
                        ]
                    },
                }
            }
        }
    }
    capture = {
        "format": collector.CAPTURE,
        "repo": "example/toy",
        "retrieved_at": "2026-11-26T00:00:00Z",
        "collector_version": collector.VERSION,
        "result": {"status": "ok", "gaps": []},
        "http_responses": [
            {
                "url": "https://api.github.com/graphql",
                "method": "POST",
                "status": 200,
                "headers": {},
                "query": "query($n0: Int!) { ... }",
                "body": json.dumps(gql_body),
            }
        ],
        "payloads": [
            {
                "repo": "example/toy", "number": 7, "thread_type": "issue",
                "thread": {
                    "id": 1007, "number": 7, "title": "Bug", "body": "Fix me", "state": "closed",
                    "html_url": "https://github.com/example/toy/issues/7",
                    "user": {"login": "alice"},
                    "created_at": "2024-02-01T00:00:00Z", "updated_at": "2024-03-01T10:00:00Z",
                },
                "unread": [],
            },
            {
                "repo": "example/toy", "number": 8, "thread_type": "pr",
                "thread": {
                    "id": 1008,
                    "number": 8,
                    "title": "Fix #7",
                    "body": "Closes #7.\n" + "Review details.\n" * 1200,
                    "state": "closed",
                    "html_url": "https://github.com/example/toy/pull/8",
                    "user": {"login": "bob"},
                    "created_at": "2024-02-15T00:00:00Z", "updated_at": "2024-03-01T10:00:00Z",
                },
                "unread": [],
            },
        ],
    }
    cap_path = tmp_path / "capture.json"
    cap_path.write_text(json.dumps(capture), encoding="utf-8")
    root = tmp_path / "ds"
    map_capture(cap_path, dataset_dir=root, dataset_id="d_gql")
    finalize_relations(root)
    meta = read_json(root / "manifest.json")
    write_manifest(root, **{k: v for k, v in meta.items() if k not in {"files", "sources"}})
    relations = read_jsonl(root / "p1/relations.jsonl")
    (closure,) = (
        r for r in relations
        if r["type"] == "Closes"
        and r["from_id"] == entity_id("PullRequest", "example/toy", 8)
        and r["to_id"] == entity_id("Issue", "example/toy", 7)
        and r["method"] == "github_api"
    )
    val = validate_dataset(root)
    assert val["status"] == "ok", val

    package = read_package(root)
    package["retrieval_index"] = {"backend": "sqlite"}
    graph = SimpleNamespace(
        snapshot=lambda _dataset: package,
        paths=lambda *_args, **_kwargs: [{
            "relation_ids": [closure["id"]],
            "entity_ids": [closure["from_id"], closure["to_id"]],
        }],
    )
    monkeypatch.setattr("historykg.query.service.GraphStore", lambda _cfg: nullcontext(graph))
    monkeypatch.setattr("historykg.query.service.verify_index", lambda *_args: None)
    monkeypatch.setattr("historykg.query.service.retrieve", lambda *_args, **_kwargs: {
        "backend": {}, "source_ids": [],
        "scores": {s["source_id"]: 1 for s in package["sources"]},
    })

    def model_stub(request, *, budget, validator):
        payload = json.loads(request["body"]["messages"][-1]["content"])
        first = payload["context"][0]
        assert "官方关闭记录" in first["title"]
        assert json.loads(first["quote"])["number"] == 7
        assert "官方关闭记录" in payload["retrieval_notices"][0]
        parsed = {"claims": [{"text": "PR #8 关闭了 Issue #7", "passages": [1]}], "gaps": []}
        validator(parsed)
        return {"status": "ok", "parsed": parsed, "run_id": request["run_id"],
                "usage": {}, "cache_hit": False}

    monkeypatch.setattr("historykg.llm.answer.run_request", model_stub)
    request = {"dataset_id": "d_gql", "question": "哪个 PR 关闭了 Issue #7？",
               "filters": {"answer_mode": "fast"}}
    result = query(request, config={"graph_expand_seeds": False})
    assert result.status == "ok", result.error
    (eid,) = result.claims[0]["evidence_ids"]
    proof = next(e for e in result.evidence if e["evidence_id"] == eid)
    origin = next(s for s in package["sources"] if s["source_id"] == proof["source_id"])
    assert proof["quote"] == origin["text"][proof["start"]:proof["end"]]
    assert proof["url"] == "https://api.github.com/graphql"
    assert proof["detail_url"] == "https://github.com/example/toy/issues/7"

    text_only = prepare_query(request, config={"system": "A", "graph_expand_seeds": False})
    assert not text_only["paths"] and not text_only["retrieval_notices"]


def test_repo_terms_filtered_from_lexical_and_decision_terms(tmp_path):
    from historykg import collector
    from historykg.ingest.github import ThreadPayload
    from historykg.ingest.index import repo_terms
    from historykg.query.retrieval import decision_terms, tokens

    assert repo_terms("pallets-eco/blinker") == {"pallets-eco", "pallets", "eco", "blinker"}
    assert "samplelib" not in tokens("SampleLib 支持 UTC 吗？", repo="org/samplelib")
    assert "utc" in tokens("SampleLib 支持 UTC 吗？", repo="org/samplelib")
    assert decision_terms("SampleLib 为什么改用 UTC？", repo="org/samplelib") == {"utc"}
    # If the query literally asks only for the repo name, keep it instead of returning empty.
    assert "samplelib" in tokens("SampleLib", repo="org/samplelib")

    db_url = "sqlite:///" + (tmp_path / "idx.sqlite3").as_posix()
    assert collector.initialize_database(db_url)["status"] == "ok"
    payloads = [
        ThreadPayload(
            repo="org/samplelib",
            number=1,
            thread_type="issue",
            thread={
                "id": 1,
                "number": 1,
                "title": "Crash in samplelib",
                "body": "samplelib samplelib samplelib fails on import",
                "html_url": "https://github.com/org/samplelib/issues/1",
                "user": {"login": "u1"},
                "created_at": "2024-01-01T00:00:00Z",
            },
        ),
        ThreadPayload(
            repo="org/samplelib",
            number=2,
            thread_type="pr",
            thread={
                "id": 2,
                "number": 2,
                "title": "datetimes are timezone-aware utc",
                "body": "closes #10",
                "html_url": "https://github.com/org/samplelib/pull/2",
                "user": {"login": "u2"},
                "created_at": "2024-01-02T00:00:00Z",
            },
        ),
    ]
    assert collector.index_threads(payloads, database_url=db_url)["status"] == "ok"
    res = collector.search_history(
        "org/samplelib", "SampleLib 改成 UTC 合并了吗？", database_url=db_url
    )
    assert [h["number"] for h in res["hits"]] == [2]


def test_resolve_seeds_prevents_historical_file_snapshots_from_starving_proposals():
    from historykg.query.retrieval import resolve_seeds

    entities = [
        {"id": f"File:snap{i:02d}", "type": "File", "key": f"f{i}", "properties": {"path": "a.py"}}
        for i in range(12)
    ] + [
        {
            "id": "Issue:iss1",
            "type": "Issue",
            "key": 1,
            "properties": {"number": 1, "title": "CustomTokenSerializer"},
        }
    ]
    subjects = [
        {
            "subject_id": f"File:snap{i:02d}",
            "repo": "demo/lib",
            "entity_type": "File",
            "display_name": "a.py",
            "aliases": ["CustomTokenSerializer", "a.py"],
            "source_ids": [],
        }
        for i in range(12)
    ] + [
        {
            "subject_id": "Issue:iss1",
            "repo": "demo/lib",
            "entity_type": "Issue",
            "display_name": "CustomTokenSerializer",
            "aliases": ["1"],
            "source_ids": [],
        }
    ]
    pkg = {"manifest": {"repo": "demo/lib"}, "entities": entities, "subjects": subjects}

    seeds, _ = resolve_seeds(
        "早年有人提议让 CustomTokenSerializer 支持永不过期，合并了吗？", pkg, []
    )
    assert seeds == ["Issue:iss1"]
    assert all(not s.startswith("File:") for s in seeds)

    # Without discussion focus, ambiguous non-path file snapshots are capped so source seeds fit.
    code_seeds, _ = resolve_seeds("CustomTokenSerializer", pkg, [])
    assert code_seeds[0] == "Issue:iss1"
    assert sum(s.startswith("File:") for s in code_seeds) <= 2


def test_inferred_search_intent_and_bilingual_expansion_guards_and_sanitizer(tmp_path, monkeypatch):
    import httpx

    from historykg.llm.expand import (
        expand_query_terms,
        sanitize_code_symbols,
        sanitize_expansion_keywords,
        sanitize_intent,
        should_expand_query,
    )
    from historykg.query.history_evidence import inferred_search_intent

    # Explicit search_intent stays unchanged; numberless lookup uses inferred_search_intent.
    q_merge = "SampleLib 把日期时间改成带时区的 UTC，那次改动真的合并了吗？"
    assert search_intent(q_merge) is None
    assert inferred_search_intent(q_merge) == "change"
    q_rel = "把日期时间改成带时区 UTC 的改动，最早进了哪个正式版？"
    assert search_intent(q_rel) is None
    assert inferred_search_intent(q_rel) == "membership"
    assert inferred_search_intent("PR #151 合并了吗？") is None
    assert inferred_search_intent("2.0.1 是哪天出的？") is None

    # Guard rules: skipped in evidence mode, explicit routed queries, releases, code, external.
    assert should_expand_query(q_merge, answer_mode="evidence") == (False, "evidence_mode")
    assert should_expand_query("PR #151 合并了吗？") == (False, "explicit_reference")
    assert should_expand_query("2.0.1 是哪天出的？") == (False, "explicit_release")
    assert should_expand_query("src/mod.py 的 load 做了什么？") == (False, "explicit_code_or_sha")
    assert should_expand_query("Was timezone-aware datetime merged?") == (False, "no_cjk")
    assert should_expand_query(
        "https://github.com/other/repo/pull/5 合并了吗？", repo="demo/lib"
    ) == (False, "external_project")
    assert should_expand_query(q_merge, repo="demo/samplelib") == (True, "eligible")
    # Colloquial phrasings missed by regex (numbered or English) trigger ambiguous_intent.
    assert should_expand_query("PR #374 发到用户手里了没？") == (True, "ambiguous_intent")
    assert should_expand_query(
        "Did the timezone-aware datetime patch ever ship to users?"
    ) == (True, "ambiguous_intent")

    # Sanitizer: strips hallucinated numbers, SHAs, URLs, repo names, filler words, duplicates.
    sanitized = sanitize_expansion_keywords(
        [
            "timezone-aware",
            "datetime",
            "UTC",
            "#151",
            "pr151",
            "issue-150",
            "1a9b8d1f9968eb24",
            "https://github.com/org/samplelib/pull/151",
            "samplelib",
            "merged",
            "2.0.0",
            "value",
            "parameter",
            "validation",
            "patch",
            "user",
            "never-expire",
        ],
        repo="org/samplelib",
        question="SampleLib 把日期时间改成带时区的 UTC，支持永不过期吗？",
    )
    assert "timezone" in sanitized and "aware" in sanitized and "datetime" in sanitized
    assert "never" in sanitized and "expire" in sanitized
    assert not any(
        bad in sanitized
        for bad in (
            "151", "pr151", "issue-150", "1a9b8d1f9968eb24", "samplelib",
            "merged", "utc", "value", "parameter", "validation", "patch", "user",
        )
    )
    assert len(sanitized) <= 8

    symbols = sanitize_code_symbols(
        ["TimedSerializer.loads()", "load_payload", "self", "#123", "1a9b8d1f", "samplelib", "a/b"],
        repo="org/samplelib",
    )
    assert symbols == ["TimedSerializer.loads", "load_payload"]
    assert sanitize_intent("membership") == "membership"
    assert sanitize_intent("bogus") == "general"

    # expand_query_terms uses non-thinking fast JSON call, caches repeat, and fails open.
    monkeypatch.setenv("DEEPSEEK_API_KEY", "unit-test-key")
    calls = []

    def ok_handler(request):
        body = json.loads(request.content)
        assert body["thinking"] == {"type": "disabled"}
        assert body["max_tokens"] == 1536
        assert body["temperature"] == 0
        calls.append(body)
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "usage": {
                    "prompt_tokens": 50,
                    "completion_tokens": 24,
                    "completion_tokens_details": {"reasoning_tokens": 0},
                },
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "membership",
                                    "keywords": [
                                        "timezone-aware", "datetime", "pr151", "samplelib",
                                    ],
                                    "code_symbols": ["TimedSerializer.loads()", "self"],
                                    "needs_diff": False,
                                    "needs_release": True,
                                    "needs_official_status": True,
                                }
                            )
                        },
                    }
                ],
            },
        )

    budget_cfg = {"ledger_path": str(tmp_path / "ledger.sqlite3"), "approved_cny": 5}
    first = expand_query_terms(
        dataset_id="ds1",
        repo="org/samplelib",
        question=q_merge,
        config={"model_id": "deepseek-flash"},
        budget=budget_cfg,
        output_root=tmp_path / "llm",
        transport=httpx.MockTransport(ok_handler),
    )
    assert first["status"] == "ok"
    assert first["terms"] == ["timezone", "aware", "timezone-aware", "datetime"]
    assert first["intent"] == "membership"
    assert first["code_symbols"] == ["TimedSerializer.loads"]
    assert first["needs_release"] is True
    assert first["needs_official_status"] is True
    assert first["needs_diff"] is False
    assert len(calls) == 1

    cached = expand_query_terms(
        dataset_id="ds1",
        repo="org/samplelib",
        question=q_merge,
        config={"model_id": "deepseek-flash"},
        budget=budget_cfg,
        output_root=tmp_path / "llm",
        transport=httpx.MockTransport(ok_handler),
    )
    assert cached["cache_hit"] is True and len(calls) == 1

    def timeout_handler(_request):
        raise httpx.ReadTimeout("simulated timeout")

    failed = expand_query_terms(
        dataset_id="ds2",
        repo="org/samplelib",
        question=q_merge,
        config={"model_id": "deepseek-flash"},
        budget=budget_cfg,
        output_root=tmp_path / "llm",
        transport=httpx.MockTransport(timeout_handler),
    )
    assert failed["status"] == "failed" and failed["terms"] == []


def test_numberless_blind_check_offline_and_expanded_regression(frozen_regression):
    from app.visuals import focus_lookup_paths, ordered_paths

    dataset, cfg = frozen_regression

    # 1. Blind-test Q2 in OFFLINE evidence-only mode: zero model calls, PR #39 official API state,
    # and graph paths focused on PR #39 with zero historical File->Defines pollution.
    def forbidden_call(**_kwargs):
        pytest.fail("Offline evidence mode must never invoke expander or answerer")

    q2 = (
        "ItsDangerous 早年有人提议让 TimedJSONWebSignatureSerializer 支持永不过期，"
        "这个提案最后真的合并了吗？请找关闭和合并状态的原文。"
    )
    res_q2 = query(
        dict(dataset_id=dataset, question=q2, filters={"answer_mode": "evidence"}),
        config={**cfg, "answerer": forbidden_call, "query_expander": forbidden_call},
    ).model_dump()
    assert res_q2["status"] == "ok"
    assert res_q2["claims"] == []
    assert "answer_ms" not in res_q2["timings_ms"]
    assert res_q2["query_expansion"]["reason"] == "evidence_mode"
    lookup_ids = set(res_q2["lookup_evidence_ids"])
    lookup_items = [e for e in res_q2["evidence"] if e["evidence_id"] in lookup_ids]
    pr39_api = [e["quote"] for e in lookup_items if e["url"].endswith("/pulls/39")]
    assert any('"merged": false' in q and '"merged_at": null' in q for q in pr39_api)
    assert any('"state": "closed"' in q for q in pr39_api)
    focused = ordered_paths(
        focus_lookup_paths(
            res_q2["paths"], res_q2["query"], focus_ids=res_q2.get("focus_seed_ids") or ()
        ),
        res_q2["claims"],
        res_q2["evidence"],
    )
    assert focused
    assert any(
        e.get("type") == "PullRequest" and e.get("properties", {}).get("number") == 39
        for e in focused[0]["entities"]
    )
    assert all(r["type"] != "Defines" for r in focused[0]["relations"])

    # 2. Blind-test Q1 with constrained bilingual keywords: PR #151 official merge SHA & graph path.
    q1 = "ItsDangerous 把日期时间改成带时区的 UTC，那次改动真的合并了吗？请给出合并提交和原文依据。"
    p_q1 = prepare_query(
        dict(dataset_id=dataset, question=q1, kind="search"),
        config={**cfg, "system": "B"},
        extra_terms=["datetime", "timezone", "aware"],
    )
    vis_q1 = render_context(p_q1["candidates"], max_characters=12000)["fragments"]
    assert any(
        f["url"].endswith("/pulls/151")
        and '"merged": true' in f["quote"]
        and "1a9b8d1f9968eb248bda69f39d373a6330b692ba" in f["quote"]
        for f in vis_q1[:4]
    )
    assert any(
        any(r["type"] == "MergedAs" for r in path["relations"])
        and any(
            e.get("type") == "PullRequest" and e.get("properties", {}).get("number") == 151
            for e in path["entities"]
        )
        for path in p_q1["paths"]
    )

    # 3. Pure-Chinese decision question with bilingual keywords finds real timezone Decisions,
    # while false-premise pure-Chinese decision still returns empty + gap notice.
    p_dec = prepare_query(
        dict(dataset_id=dataset, question="为什么把日期时间改成带时区？", kind="search"),
        config={**cfg, "system": "B"},
        extra_terms=["datetime", "timezone", "aware"],
    )
    assert p_dec["search_intent"] == "decision"
    assert not p_dec["retrieval_notices"]
    assert any(path["entity_ids"][0].startswith("Decision:") for path in p_dec["paths"])

    p_false = prepare_query(
        dict(dataset_id=dataset, question="为什么移除了区块链支付？", kind="search"),
        config={**cfg, "system": "B"},
        extra_terms=["blockchain", "payment"],
    )
    assert p_false["search_intent"] == "decision"
    assert p_false["retrieval_notices"]
    assert all(
        not n.startswith("Decision:") for path in p_false["paths"] for n in path["entity_ids"]
    )

    # 4. Colloquial numbered shipping question routed via structured query_hints (ambiguous_intent).
    q_colloq_pr = "PR #374 发到用户手里了没？"
    p_colloq_pr = prepare_query(
        dict(dataset_id=dataset, question=q_colloq_pr, kind="search"),
        config={**cfg, "system": "B"},
        query_hints={"intent": "membership", "needs_release": True},
    )
    assert p_colloq_pr["search_intent"] is None
    assert p_colloq_pr["effective_intent"] == "membership"
    vis_colloq_pr = render_context(p_colloq_pr["candidates"], max_characters=12000)["fragments"]
    assert any(
        f["url"].endswith("/pulls/374") and '"merged": true' in f["quote"]
        for f in vis_colloq_pr
    )
    assert any(
        "2.2.0 →" in (f.get("title") or "") and "包含 " in (f.get("title") or "")
        for f in vis_colloq_pr
    )

    # 5. Colloquial numberless shipping upgrades to membership + ReachableIn release proofs.
    q_colloq_ship = "那个把日期时间改成带时区的补丁，最后到底发到用户手里没有？"
    p_colloq_ship = prepare_query(
        dict(dataset_id=dataset, question=q_colloq_ship, kind="search"),
        config={**cfg, "system": "B"},
        extra_terms=["datetime", "timezone", "aware"],
        query_hints={"intent": "membership", "needs_release": True},
    )
    assert p_colloq_ship["effective_intent"] == "membership"
    vis_ship = render_context(p_colloq_ship["candidates"], max_characters=12000)["fragments"]
    assert any(f["url"].endswith("/pulls/151") and '"merged": true' in f["quote"] for f in vis_ship)
    assert any(
        "2.0.0 →" in (f.get("title") or "") and "包含 " in (f.get("title") or "")
        for f in vis_ship
    ) or any(
        "官方 PR #151" in f["quote"] and "最早正式版：2.0.0" in f["quote"]
        for f in vis_ship
    )

    # 6. Compound Decision + Release returns BOTH rationale discussions AND ReachableIn proofs.
    q_compound = "为什么去掉 simplejson？最早进了哪个正式版？"
    p_compound = prepare_query(
        dict(dataset_id=dataset, question=q_compound, kind="search"),
        config={**cfg, "system": "B"},
        query_hints={"intent": "decision", "needs_release": True},
    )
    assert p_compound["effective_intent"] == "decision"
    assert any(
        any(r["type"] == "ReachableIn" for r in path["relations"])
        for path in p_compound["paths"]
    )
    vis_comp = render_context(p_compound["candidates"], max_characters=12000)["fragments"]
    assert any("/pull/152" in f["url"] or "/pulls/152" in f["url"] for f in vis_comp)
    assert any(
        "2.0.0 →" in (f.get("title") or "") and "包含 " in (f.get("title") or "")
        for f in vis_comp
    ) or any(
        "官方 PR #152" in f["quote"] and "最早正式版：2.0.0" in f["quote"]
        for f in vis_comp
    )

    # 7. Path-free code lookup via structured code_symbols AST scan.
    q_code = "TimedSerializer 的 loads 方法是怎么检查过期时间的？"
    p_code = prepare_query(
        dict(dataset_id=dataset, question=q_code, kind="search"),
        config={**cfg, "system": "B"},
        query_hints={"intent": "code", "code_symbols": ["TimedSerializer.loads"]},
    )
    assert p_code["effective_intent"] == "code"
    assert "src/itsdangerous/timed.py#L" in (p_code["candidates"][0].get("detail_url") or "")
    vis_code = render_context(p_code["candidates"], max_characters=12000)["fragments"]
    assert any(
        "src/itsdangerous/timed.py#L" in (f.get("title") or "")
        and "def loads" in f["quote"]
        for f in vis_code
    )

    # 8. Tagless release overview query returns official release list + HasRelease paths.
    q_rel_list = "ItsDangerous 有哪些正式版？分别是什么时候发布的？"
    p_rel_list = prepare_query(
        dict(dataset_id=dataset, question=q_rel_list, kind="search"),
        config={**cfg, "system": "B"},
        query_hints={"intent": "release"},
    )
    assert p_rel_list["effective_intent"] == "release"
    assert any(
        any(r["type"] == "HasRelease" for r in path["relations"])
        for path in p_rel_list["paths"]
    )
    assert p_rel_list["candidates"]
    assert "正式版清单" in (p_rel_list["candidates"][0].get("title") or "")
    assert "未找到" not in (p_rel_list["candidates"][0].get("title") or "")


def test_structured_query_understanding_ast_and_tagless_release_unit():
    from historykg.query.history_evidence import python_method_passages

    repo = "demo/library"
    head_sha = "a" * 40
    code_text = (
        "class SampleSigner:\n"
        "    def verify(self, token):\n"
        "        return bool(token)\n"
    )
    test_text = (
        "class SampleSigner:\n"
        "    def verify(self, token):\n"
        "        return False\n"
    )
    sources = [
        source(
            "api_response",
            {"object": {"sha": head_sha}},
            f"https://api.github.com/repos/{repo}/git/ref/heads/main",
            1,
        ),
        {
            "kind": "code",
            "text": test_text,
            "source_id": "code-test",
            "url": f"https://github.com/{repo}/blob/{head_sha}/tests/test_signer.py",
            "repo": repo,
        },
        {
            "kind": "code",
            "text": code_text,
            "source_id": "code-src",
            "url": f"https://github.com/{repo}/blob/{head_sha}/src/demo/signer.py",
            "repo": repo,
        },
        source(
            "api_response",
            [
                {
                    "tag_name": "1.0.0",
                    "published_at": "2023-01-01T00:00:00Z",
                    "draft": False,
                    "prerelease": False,
                    "html_url": f"https://github.com/{repo}/releases/tag/1.0.0",
                },
                {
                    "tag_name": "2.0.0rc1",
                    "published_at": "2024-01-01T00:00:00Z",
                    "draft": False,
                    "prerelease": True,
                    "html_url": f"https://github.com/{repo}/releases/tag/2.0.0rc1",
                },
                {
                    "tag_name": "2.0.0",
                    "published_at": "2024-02-01T00:00:00Z",
                    "draft": False,
                    "prerelease": False,
                    "html_url": f"https://github.com/{repo}/releases/tag/2.0.0",
                },
            ],
            f"https://api.github.com/repos/{repo}/releases",
            2,
        ),
    ]
    # Path-free AST lookup prioritizes src/ ahead of tests/ and attaches line anchor.
    code_hits = python_method_passages(
        sources, repo, "SampleSigner 的 verify 方法做了什么？", symbol_hints=["SampleSigner.verify"]
    )
    assert code_hits
    assert code_hits[0]["detail_url"].startswith(
        f"https://github.com/{repo}/blob/{head_sha}/src/demo/signer.py#L2-L3"
    )
    assert "def verify" in code_hits[0]["quote"]

    # Tagless release overview lists official releases only (excluding prerelease) in reverse order.
    pkg = {"manifest": {"repo": repo}, "entities": [], "relations": [], "sources": sources}
    rel_hits = historical_passages(pkg, "这个项目有哪些正式版？", "release", [])
    assert len(rel_hits) == 2
    assert "2.0.0, 1.0.0" in (rel_hits[0].get("title") or "")
    assert "未找到" not in (rel_hits[0].get("title") or "")


def test_query_entry_expansion_fail_open_usage_merge_and_evidence_zero_call(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from historykg.io import make_source

    src = make_source(
        dataset_id="d_exp",
        repo="org/samplelib",
        kind="pr_body",
        url="https://github.com/org/samplelib/pull/5",
        origin_key="org/samplelib:body:5",
        text="Add timezone-aware datetime parsing.",
        title="timezone-aware datetime",
        retrieved_at="2026-12-04T00:00:00Z",
    )
    package = {
        "manifest": {
            "dataset_id": "d_exp",
            "repo": "org/samplelib",
            "profile_version": "course_small_v1",
            "gaps": [],
        },
        "dataset_dir": str(tmp_path),
        "fingerprint": "fp-exp",
        "retrieval_index": {"backend": "sqlite"},
        "sources": [src],
        "entities": [],
        "relations": [],
        "evidence": [],
        "subjects": [],
    }
    graph = SimpleNamespace(
        snapshot=lambda _dataset: package,
        paths=lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr("historykg.query.service.GraphStore", lambda _cfg: nullcontext(graph))
    monkeypatch.setattr("historykg.query.service.verify_index", lambda *_args: None)
    seen_extra = []

    def fake_retrieve(question, pkg, *, database_url, scoped_url=None, extra_terms=None,
                      prioritize_titles=False):
        seen_extra.append((question, list(extra_terms or ())))
        return {
            "backend": {},
            "source_ids": [src["source_id"]],
            "scores": {src["source_id"]: 1.0},
            "origins": {},
            "raw_discussion": {"status": "ok", "hits": []},
            "mapped_hits": [],
        }

    monkeypatch.setattr("historykg.query.service.retrieve", fake_retrieve)

    def fake_answerer(**kwargs):
        from historykg.ids import evidence_id

        assert kwargs["question"] == "把日期时间改成带时区了吗？"
        frag = kwargs["context"][0]
        eid = evidence_id("org/samplelib", frag["source_id"], 0, len(frag["quote"]), frag["quote"])
        return {
            "status": "ok",
            "claims": [{"text": "已支持", "evidence_ids": [eid]}],
            "evidence": [{**frag, "dataset_id": "d_exp", "evidence_id": eid}],
            "gaps": [],
            "run_id": "ans-1",
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "known_usage_attempts": 1,
                "actual_requests": 1,
                "charged_upper_cny": 0.001,
                "new_charge_upper_cny": 0.001,
            },
            "context": {"fragments": kwargs["context"]},
        }

    def fake_expander(**_kwargs):
        return {
            "status": "ok",
            "terms": ["timezone-aware", "datetime", "#999", "samplelib"],
            "run_id": "exp-1",
            "elapsed_ms": 120.5,
            "cache_hit": False,
            "usage": {
                "prompt_tokens": 40,
                "completion_tokens": 10,
                "known_usage_attempts": 1,
                "actual_requests": 1,
                "charged_upper_cny": 0.0005,
                "new_charge_upper_cny": 0.0005,
            },
        }

    req = {"dataset_id": "d_exp", "question": "把日期时间改成带时区了吗？"}
    res = query(
        req,
        config={
            "answerer": fake_answerer,
            "query_expander": fake_expander,
            "query_output_root": str(tmp_path / "q"),
        },
    ).model_dump()
    assert res["status"] == "ok"
    assert res["query_expansion"]["terms"] == ["timezone", "aware", "timezone-aware", "datetime"]
    assert seen_extra[-1] == (
        "把日期时间改成带时区了吗？",
        ["timezone", "aware", "timezone-aware", "datetime"],
    )
    assert res["usage"]["actual_requests"] == 2
    assert res["usage"]["prompt_tokens"] == 140
    assert res["usage"]["charged_upper_cny"] == 0.0015
    assert res["timings_ms"]["expand_ms"] == 120.5

    # If the expander raises, query() fails open and still answers normally.
    def broken_expander(**_kwargs):
        raise RuntimeError("network hiccup")

    res_fail_open = query(
        req,
        config={
            "answerer": fake_answerer,
            "query_expander": broken_expander,
            "query_output_root": str(tmp_path / "q"),
        },
    ).model_dump()
    assert res_fail_open["status"] == "ok"
    assert res_fail_open["query_expansion"]["status"] == "failed"
    assert res_fail_open["query_expansion"]["terms"] == []

    # Evidence-only mode must NEVER invoke expander or answerer.
    def forbidden(**_kwargs):
        pytest.fail("Evidence mode must never invoke expander or answerer")

    res_ev = query(
        {**req, "filters": {"answer_mode": "evidence"}},
        config={
            "answerer": forbidden,
            "query_expander": forbidden,
            "query_output_root": str(tmp_path / "q"),
        },
    ).model_dump()
    assert res_ev["status"] == "ok"
    assert res_ev["query_expansion"]["reason"] == "evidence_mode"
    assert "answer_ms" not in res_ev["timings_ms"]


def test_portable_git_evidence_pairs_exact_merge_with_release_and_patch(tmp_path):
    from historykg.io import make_source, write_jsonl
    from historykg.query.frozen_git import FILENAME

    repo, dataset_id = "demo/library", "dataset:portable"
    merged_sha, rejected_sha = "1" * 40, "2" * 40

    def receipt(sha, check, body):
        return make_source(
            dataset_id=dataset_id, repo=repo, kind="git_output",
            url=f"https://github.com/{repo}/commit/{sha}", text=body,
            origin_key=f"git:{sha}:{check}", retrieved_at="2026-11-16T00:00:00Z",
            git_metadata={"check": check, "commit_sha": sha},
        )

    patch = (
        "diff --git a/README.rst b/README.rst\n"
        "--- a/README.rst\n+++ b/README.rst\n@@ -1 +1 @@\n-old line\n+new line\n"
    )
    original = [
        receipt(merged_sha, "release_membership", "1.0 不包含；1.1 包含\n"),
        receipt(merged_sha, "first_parent_patch", patch),
        receipt(rejected_sha, "first_parent_patch", patch.replace("new line", "rejected line")),
    ]
    write_jsonl(tmp_path / FILENAME, original)
    package = {
        "manifest": {"repo": repo, "dataset_id": dataset_id},
        "dataset_dir": str(tmp_path),
        "entities": [],
        "sources": [
            source("api_response", dict(merged=merged, merge_commit_sha=sha, merged_at=None),
                   f"https://api.github.com/repos/{repo}/pulls/{num}", num)
            for num, sha, merged in [(42, merged_sha, True), (43, rejected_sha, False)]
        ],
    }
    passages = decision_passages(
        {**package, "evidence": []}, "这个改动为什么做，哪一个正式版收进去了？", [],
        needs_release=True, needs_diff=True, extra_numbers=[42, 43],
    )
    assert any("1.0 不包含；1.1 包含" in f["quote"] for f in passages[:3])
    assert any("README.rst" in f["quote"] and "+new line" in f["quote"] for f in passages)
    assert not any("+rejected line" in f["quote"] for f in passages)
    for receipt_source in original[:2]:
        selected = [f for f in passages if f["source_id"] == receipt_source["source_id"]]
        assert selected
        assert all(
            f["quote"] == receipt_source["text"][f["start"]:f["end"]] for f in selected
        )


def test_release_discussion_and_created_time_retain_exact_official_offsets():
    repo = "demo/library"
    raw = source("api_response", [{
        "tag_name": "1.2.3", "draft": False, "prerelease": False,
        "created_at": "2026-11-01T15:00:00Z", "published_at": "2026-11-01T15:00:09Z",
        "body": "Maintenance moves to the stable release branch.",
    }], f"https://api.github.com/repos/{repo}/releases", 1)
    package = {"manifest": {"repo": repo}, "entities": [], "sources": [raw]}
    parts = historical_passages(package, "1.2.3 的创建时间、公告和发布时间？", "release", [])
    assert any("15:00:09Z" in p["quote"] for p in parts)
    assert any("15:00:00Z" in p["quote"] and "9 秒" in p["title"] for p in parts)
    assert any("Maintenance moves" in p["quote"] for p in parts)
    assert all(p["quote"] == raw["text"][p["start"]:p["end"]] for p in parts)
