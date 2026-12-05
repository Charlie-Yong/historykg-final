"""Replay the locked paired A/B experiment with one shared query interpretation per question."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from historykg.io import read_json, write_json
from historykg.llm.expand import expand_query_terms, should_expand_query
from historykg.pipeline import query_config
from historykg.query import query
from historykg.query.frozen_git import FILENAME


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(protocol_path, digest, settings_path, out):
    if sha256(protocol_path) != digest:
        raise ValueError("题目和判据与实验前锁定的校验值不一致")
    protocol = read_json(protocol_path)
    project = read_json(settings_path)
    frozen = Path(project["dataset_dir"])
    manifest = read_json(frozen / "manifest.json")
    dataset_id, repo = manifest["dataset_id"], manifest["repo"]
    if protocol["dataset_id"] != dataset_id:
        raise ValueError("题组和冻结数据集不一致")
    config = query_config(project)
    out.mkdir(parents=True, exist_ok=False)
    budget = {**config["budget"], "ledger_path": out / "usage.sqlite3"}
    results = []
    for index, case in enumerate(protocol["questions"]):
        key, question = case["id"], case["question"]
        if not key.isalnum():
            raise ValueError("题号必须是单个字母数字标识")
        eligible, reason = should_expand_query(question, kind="search", answer_mode="fast")
        shared = (
            expand_query_terms(
                dataset_id=dataset_id, repo=repo, question=question, config=config["answer"],
                budget=budget, output_root=out / "shared-expansion",
            )
            if eligible else {"status": "skipped", "reason": reason, "terms": []}
        )
        # Only the shared stage is billed for interpretation. Both arms receive its same fields.
        injected_hint = {k: v for k, v in shared.items() if k not in {"usage", "elapsed_ms"}}

        def shared_expansion(*, snapshot=injected_hint, **_kwargs):
            return snapshot

        order = ("A", "B") if index % 2 == 0 else ("B", "A")
        row = {"id": key, "family": case["family"], "order": order, "shared_expansion": shared}
        for arm in order:
            out_arm = out / arm
            arm_budget = {**budget, "ledger_path": out_arm / "usage.sqlite3"}
            started = time.perf_counter()
            value = query(
                {"dataset_id": dataset_id, "question": question, "kind": "search",
                 "filters": {"answer_mode": "fast"}},
                config={**config, "system": arm, "budget": arm_budget, "query_expansion": True,
                        "query_expander": shared_expansion, "answer_output_root": out_arm / "model",
                        "query_output_root": out_arm / "queries"},
            ).model_dump(mode="json")
            elapsed = round(time.perf_counter() - started, 3)
            detail = value.get("artifacts", {}).get("query_run")
            raw = read_json(Path(detail) / "retrieval.json") if detail else {}
            actual = raw.get("answer") or {}
            write_json(out_arm / f"{key}.json", value)
            row[arm] = {
                "status": value["status"], "seconds": elapsed, "usage": value.get("usage"),
                "cache_hit": actual.get("cache_hit"), "new_requests": actual.get("new_requests"),
                "intent": raw.get("effective_intent"), "paths": len(value["paths"]),
            }
            print(json.dumps({"id": key, "arm": arm, **row[arm]}, ensure_ascii=False), flush=True)
        results.append(row)
        write_json(out / "run.json", {
            "protocol_sha256": digest, "dataset_id": dataset_id,
            "base_sources_sha256": sha256(frozen / "sources.jsonl"),
            "git_evidence_sha256": sha256(frozen / FILENAME),
            "settings": {"answer": config["answer"], "query_mode": "cypher_subgraph"},
            "results": results,
        })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", required=True, type=Path)
    parser.add_argument("--protocol-sha256", required=True)
    parser.add_argument("--settings", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    run(args.protocol, args.protocol_sha256, args.settings, args.out)


if __name__ == "__main__":
    main()
