"""Lookup for portable, hash-checked receipts derived from the frozen bare Git history."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from historykg.contracts import SourceDocument
from historykg.io import read_json, read_jsonl

FILENAME = "git-evidence.jsonl"
SHA = re.compile(r"[0-9a-f]{40}")


def default_branch_sha(dataset_dir, manifest: dict) -> str | None:
    coverage = manifest.get("coverage") or {}
    head = (coverage.get("history_inventory") or {}).get("default_branch_sha")
    head = head or manifest.get("default_branch_sha")
    plan = Path(dataset_dir) / "p3/plan.json" if dataset_dir else None
    if not head and plan and plan.is_file():
        head = (read_json(plan).get("inventory") or {}).get("default_branch_sha")
    return head if isinstance(head, str) and SHA.fullmatch(head) else None


@lru_cache(maxsize=8)
def _read(path: Path, modified_ns: int, size: int) -> dict[tuple[str, str], dict]:
    index = {}
    for source in read_jsonl(path):
        SourceDocument.model_validate(source)
        meta = source.get("git_metadata") or {}
        sha, check = meta.get("commit_sha", ""), meta.get("check")
        if check == "file_snapshot" and source["kind"] == "code" and meta.get("path"):
            check = f"file_snapshot:{meta['path']}"
        elif source["kind"] != "git_output" or check not in {
            "release_membership", "first_parent_patch"
        }:
            raise ValueError("便携 Git 查证回执格式错误")
        if not SHA.fullmatch(sha) or (sha, check) in index:
            raise ValueError("便携 Git 查证回执格式错误或提交重复")
        if check == "release_membership":
            release_checks(source, sha)
            other_tag_checks(source, sha)
        if check == "first_parent_patch" and "name_status_end" in meta:
            end = meta["name_status_end"]
            if (type(end) is not int or not 0 < end < len(source["text"])
                    or not source["text"][end:].startswith("diff --git ")):
                raise ValueError("便携 Git 补丁的文件清单区间无效")
        index[sha, check] = source
    return index


def git_receipts(dataset_dir, *, dataset_id: str, repo: str,
                 filename: str = FILENAME) -> dict[tuple[str, str], dict]:
    if not dataset_dir:
        return {}
    path = Path(dataset_dir) / filename
    if not path.is_file():
        return {}
    stat = path.stat()
    receipts = _read(path.resolve(), stat.st_mtime_ns, stat.st_size)
    if any(s["dataset_id"] != dataset_id or s["repo"] != repo for s in receipts.values()):
        raise ValueError("便携 Git 查证回执与冻结仓库或数据集不符")
    return receipts


def release_checks(source: dict, sha: str) -> list[dict]:
    """Read verdicts from the hashed quotation, including early portable receipts."""
    checks = []
    for line in source["text"].splitlines():
        if line.startswith("其他冻结 GitHub 预发布及仓库历史标签"):
            break
        fields = line.rsplit(" · ", 4)
        if len(fields) != 5 or fields[-1] not in {f"包含 {sha}", f"不包含 {sha}"}:
            continue
        tag, published, tip, count, verdict = fields
        count_match = re.fullmatch(r"(\d+) 个提交", count)
        if not tag or not SHA.fullmatch(tip) or not count_match:
            raise ValueError("便携 Git 正式版逐项回执无效")
        checks.append(dict(tag_name=tag, published_at=published, tip=tip,
                           commit_count=int(count_match[1]), contains=verdict == f"包含 {sha}"))
    metadata = source["git_metadata"]
    if "releases" in metadata and metadata["releases"] != checks:
        raise ValueError("便携 Git 结构化核验结果与冻结原文不一致")
    if checks and metadata.get("tags", [row["tag_name"] for row in checks]) != [
        row["tag_name"] for row in checks
    ]:
        raise ValueError("便携 Git 正式版清单与冻结原文不一致")
    return checks


def other_tag_checks(source: dict, sha: str) -> list[dict]:
    """Verify the typed tag verdicts against the separate frozen receipt section."""
    _, separator, section = source["text"].partition("\n其他冻结 GitHub 预发布及仓库历史标签")
    checks = []
    if separator:
        for line in section.splitlines()[1:]:
            tag, kind, committed, tip, count, verdict = line.rsplit(" · ", 5)
            count_match = re.fullmatch(r"(\d+) 个提交", count)
            if (not tag or kind not in {"预发布(prerelease=true)", "普通Git标签(无GitHub Release对象)"}
                    or not SHA.fullmatch(tip) or not count_match
                    or verdict not in {f"包含 {sha}", f"不包含 {sha}"}):
                raise ValueError("便携 Git 历史标签逐项回执无效")
            checks.append(dict(tag_name=tag, tag_kind=kind, committed_at=committed, tip=tip,
                               commit_count=int(count_match[1]), contains=verdict == f"包含 {sha}"))
    if source["git_metadata"].get("other_tags", []) != checks:
        raise ValueError("便携 Git 历史标签核验结果与冻结原文不一致")
    return checks


def patches_by_thread(dataset_dir, *, dataset_id: str, repo: str) -> dict[int, str]:
    receipts = git_receipts(dataset_dir, dataset_id=dataset_id, repo=repo)
    by_thread = {}
    for (sha, check), source in receipts.items():
        if check != "release_membership":
            continue
        patch = receipts.get((sha, "first_parent_patch"))
        if patch:
            first = source["text"].split("\n", 1)[0]
            for number in re.findall(r"#(\d+)", first):
                by_thread[int(number)] = patch["text"]
    return by_thread
