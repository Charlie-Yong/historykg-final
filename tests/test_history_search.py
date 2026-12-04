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
    assert any(t.startswith("2.2.0 →") and "包含 bc88e945" in t for t in titles_u6[:8])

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
    assert any(t.startswith("2.2.0 →") and "包含 05c805fc" in t for t in titles_big[:8])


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
