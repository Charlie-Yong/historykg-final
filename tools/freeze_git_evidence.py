"""Build portable Git receipts from a frozen dataset and its existing local bare history."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from historykg.io import make_source, read_json, read_jsonl, write_jsonl
from historykg.query.frozen_git import FILENAME, SHA, default_branch_sha, git_receipts
from historykg.query.history_evidence import instant, release_records

PATCH_MAX_BYTES = 65_536
FILE_MAX_BYTES = 1_048_576


def build(dataset: Path, git_dir: Path, output: Path) -> dict:
    manifest = read_json(dataset / "manifest.json")
    repo, dataset_id = manifest["repo"], manifest["dataset_id"]
    sources = read_jsonl(dataset / "sources.jsonl")
    base_url = f"https://github.com/{repo}"
    pr_url = re.compile(rf"https://api\.github\.com/repos/{re.escape(repo)}/pulls/(\d+)")
    merged = {}
    for source in sources:
        matched = pr_url.fullmatch(source["url"])
        if source["kind"] == "api_response" and matched:
            record = json.loads(source["text"])
            sha = record.get("merge_commit_sha") or ""
            if record.get("merged") is True and SHA.fullmatch(sha):
                merged.setdefault(sha, []).append(int(matched[1]))

    def git(*args):
        return subprocess.check_output(
            ["git", f"--git-dir={git_dir}", "--no-replace-objects", *args], timeout=30
        )

    if git("rev-parse", "--is-bare-repository").strip() != b"true":
        raise ValueError("需要现有 Git 裸仓库")
    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("浅克隆无法证明完整历史中的缺席")

    release_url = f"https://api.github.com/repos/{repo}/releases"
    tags_url = f"https://api.github.com/repos/{repo}/tags"
    release_tags, frozen_tags = set(), {}
    for item in sources:
        endpoint = item["url"].split("?")[0]
        if item["kind"] != "api_response" or endpoint not in {release_url, tags_url}:
            continue
        for row in json.loads(item["text"]):
            if endpoint == release_url and isinstance(row.get("tag_name"), str):
                release_tags.add(row["tag_name"])
            if endpoint == tags_url and isinstance(row.get("name"), str):
                frozen_tags[row["name"]] = (row.get("commit") or {}).get("sha")

    official = {
        row["tag_name"]: row
        for row, *_ in release_records(sources, repo, None)
        if row.get("draft") is False and row.get("prerelease") is False
    }
    previews = {
        row["tag_name"] for row, *_ in release_records(sources, repo, None)
        if row.get("draft") is False and row.get("prerelease") is True
    }

    def walk(tag):
        tip = git("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}").decode("ascii").strip()
        if frozen_tags.get(tag) and tip != frozen_tags[tag]:
            raise ValueError(f"标签 {tag} 的 Git 端点与冻结清单不符")
        commits = set(git("rev-list", tip).decode("ascii").splitlines())
        if tip not in commits or not all(SHA.fullmatch(sha) for sha in commits):
            raise ValueError(f"标签 {tag} 的 Git 历史格式错误")
        return tip, commits

    release_history = [(tag, row["published_at"], *walk(tag))
                       for tag, row in sorted(official.items(), key=lambda entry: (
                           instant(entry[1]["published_at"]), entry[0]))]
    other_history = []
    for tag in sorted(previews | (frozen_tags.keys() - release_tags)):
        tip, commits = walk(tag)
        committed = git("show", "-s", "--format=%cI", tip).decode("ascii").strip()
        kind = "预发布(prerelease=true)" if tag in previews else "普通Git标签(无GitHub Release对象)"
        other_history.append((tag, kind, committed, tip, commits))
    other_history.sort(key=lambda row: (instant(row[2]), row[0]))

    def source(sha, check, body, url, metadata, *, kind="git_output", suffix=""):
        return make_source(
            dataset_id=dataset_id, repo=repo, kind=kind, url=url, text=body,
            origin_key=f"portable-git:{check}:{sha}{suffix}", retrieved_at=manifest["retrieved_at"],
            trust_tier="authoritative",
            git_metadata={"check": check, "commit_sha": sha, **metadata},
        )

    records = []
    omitted = []
    truncated = 0
    for sha, numbers in sorted(merged.items()):
        states = [(tag, published, tip, len(commits), sha in commits)
                  for tag, published, tip, commits in release_history]
        included = [tag for tag, _, _, _, found in states if found]
        earliest_index = next((i for i, row in enumerate(states) if row[-1]), None)
        prior = states[earliest_index - 1][0] if earliest_index else None
        summary = (f"最早正式版：{included[0]}" if included else
                   "冻结正式版全部不包含该合并提交" if states else "冻结 GitHub Releases 无正式版记录")
        lines = [
            f"官方 PR {', '.join(f'#{n}' for n in sorted(numbers))} 的合并提交：{sha}",
            f"核对冻结的 {len(states)} 个 GitHub 正式版（draft=false, prerelease=false），"
            f"按 UTC 发布时间排序。{summary}。",
            "从完整裸仓执行 git rev-list <标签提交>，搜索完整合并 SHA。"
            "每一行记录对应的标签端点、提交数与精确匹配结果。",
            *(f"{tag} · {published} · {tip} · {count} 个提交 · "
              f"{'包含' if found else '不包含'} {sha}"
              for tag, published, tip, count, found in states),
        ]
        other_checks = [dict(tag_name=tag, tag_kind=kind, committed_at=date, tip=tip,
                             commit_count=len(commits), contains=sha in commits)
                        for tag, kind, date, tip, commits in other_history]
        lines.extend(["", "其他冻结 GitHub 预发布及仓库历史标签（按端点提交时间排序）",
                      *(f"{row['tag_name']} · {row['tag_kind']} · {row['committed_at']} · "
                        f"{row['tip']} · {row['commit_count']} 个提交 · "
                        f"{'包含' if row['contains'] else '不包含'} {sha}" for row in other_checks)])
        records.append(source(
            sha, "release_membership", "\n".join(lines) + "\n", f"{base_url}/releases",
            {"tags": [row[0] for row in states], "returncode": 0,
             "previous_excluding_release": prior,
             "other_tags": other_checks,
             "releases": [dict(tag_name=tag, published_at=published, tip=tip,
                               commit_count=count, contains=found)
                          for tag, published, tip, count, found in states]},
        ))

        exists = subprocess.run(
            ["git", f"--git-dir={git_dir}", "--no-replace-objects", "cat-file", "-e",
             f"{sha}^{{commit}}"], capture_output=True, timeout=30, check=False,
        )
        if exists.returncode:
            omitted.append({"commit_sha": sha, "reason": "commit_outside_frozen_git_objects"})
            continue
        parents = git("show", "-s", "--format=%P", sha).decode("ascii").split()
        if not parents or not SHA.fullmatch(parents[0]):
            omitted.append({"commit_sha": sha, "reason": "no_first_parent"})
            continue
        parent = parents[0]
        name_command = ["diff", "--no-ext-diff", "--no-textconv", "--name-status", parent, sha, "--"]
        name_status = git(*name_command).decode("utf-8")
        header = f"变更文件清单（git diff --name-status）\n{name_status}\n"
        command = ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--unified=2",
                   parent, sha, "--"]
        diff = git(*command)
        if not diff:
            omitted.append({"commit_sha": sha, "reason": "empty_diff"})
            continue
        clipped = len(diff) > PATCH_MAX_BYTES
        try:
            # Validate the original encoding before taking a prefix on a line boundary.
            diff.decode("utf-8")
        except UnicodeDecodeError:
            omitted.append({"commit_sha": sha, "reason": "non_utf8"})
            continue
        if clipped:
            truncated += 1
            prefix = diff[:PATCH_MAX_BYTES].rsplit(b"\n", 1)[0].decode("utf-8", "ignore")
            stat = git("diff", "--no-ext-diff", "--no-textconv", "--stat=1000", parent, sha, "--")
            patch = f"{prefix}\n\n[补丁已截断，原始 {len(diff)} 字节；完整文件统计如下]\n"
            patch += stat.decode("utf-8", "replace")
        else:
            patch = diff.decode("utf-8")
        records.append(source(
            sha, "first_parent_patch", header + patch, f"{base_url}/commit/{sha}",
            {"command": ["git", *command], "first_parent": parent, "returncode": 0,
             "truncated": clipped, "name_status_command": ["git", *name_command],
             "name_status_end": len(header)},
        ))
    head = default_branch_sha(dataset, manifest)
    file_count = 0
    if head:
        from urllib.parse import quote

        for entry in git("ls-tree", "-rlz", head).split(b"\0"):
            if not entry:
                continue
            header, raw_path = entry.split(b"\t", 1)
            _, object_type, oid, size = header.split()
            if object_type != b"blob" or int(size) > FILE_MAX_BYTES:
                continue
            content = git("cat-file", "blob", oid.decode("ascii"))
            if b"\0" in content:
                continue
            try:
                body, path = content.decode("utf-8"), raw_path.decode("utf-8")
            except UnicodeDecodeError:
                continue
            records.append(source(
                head, "file_snapshot", body, f"{base_url}/blob/{head}/{quote(path)}",
                {"path": path, "blob_sha": oid.decode("ascii"), "returncode": 0},
                kind="code", suffix=f":{path}",
            ))
            file_count += 1
    write_jsonl(output, records)
    git_receipts(output.parent, dataset_id=dataset_id, repo=repo, filename=output.name)
    return {
        "dataset_id": dataset_id, "formal_releases": len(release_history),
        "prerelease_tags": len(previews), "historical_git_tags": len(other_history) - len(previews),
        "membership_receipts": len(merged), "patch_receipts": len(merged) - len(omitted),
        "omitted_patches": omitted, "truncated_patches": truncated,
        "default_branch_file_snapshots": file_count, "total_records": len(records),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--git-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.dataset, args.git_dir, args.output or args.dataset / FILENAME),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
