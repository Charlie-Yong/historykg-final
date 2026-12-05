"""Run locked Stage 2 first answers, with independent ledgers and blind packets."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import random
import secrets
import sqlite3
import time
from collections import Counter
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from historykg.io import read_jsonl
from historykg.llm import gateway
from historykg.llm.budget import BudgetLedger
from historykg.query import query

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parents[2]
NEO4J = "bolt://127.0.0.1:17687"
STAGE3_NEO4J = "bolt://127.0.0.1:18687"
ARMS = ("kg_agent", "text_agent", "evidence_only")
REPOS = {"itsdangerous": "frozen-itsdangerous", "blinker": "frozen-blinker"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    gateway.save_json(path, value)


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        count = db.execute("SELECT count(*) FROM attempts").fetchone()[0]
        micro = db.execute("SELECT coalesce(sum(charged),0) FROM attempts").fetchone()[0]
    sidecars = {}
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(str(path) + suffix)
        if sidecar.exists():
            sidecars[suffix] = file_sha(sidecar)
    return {"sha256": file_sha(path), "attempts": count, "micro_cny": micro, "sidecars": sidecars}


def citation_audit(result, sources):
    rows = []
    evidence = result["evidence"]
    unique_ids = {item["evidence_id"] for item in evidence}
    dangling = sorted({eid for ref in result["claims"] + result["paths"] for eid in ref["evidence_ids"]}
                      .union(result.get("lookup_evidence_ids") or []) - unique_ids)
    for item in evidence:
        start, end = item["start"], item["end"]
        original = sources.get(item["source_id"])
        valid = (original is not None and item["dataset_id"] == original["dataset_id"]
                 and item["url"] == original["url"]
                 and item["text_sha256"] == original["text_sha256"]
                 and type(start) is int and type(end) is int
                 and 0 <= start < end <= len(original["text"])
                 and original["text"][start:end] == item["quote"])
        rows.append({"evidence_id": item["evidence_id"], "source_id": item["source_id"],
                     "start": start, "end": end, "valid": valid})
    return {"checked": len(rows), "valid": sum(row["valid"] for row in rows),
            "duplicate_ids": len(rows) - len(unique_ids), "dangling_ids": dangling, "rows": rows}


def model_runner(events):
    def run(prepared, **kwargs):
        started = time.perf_counter()
        result = gateway.run_request(prepared, **kwargs)
        events.append({
            "step": prepared["body"].get("step"),
            "duration_ms": round((time.perf_counter() - started) * 1000, 3),
            "run_id": result.get("run_id"),
            "status": result["status"], "error": result.get("error"),
            "new_requests": result.get("new_requests", 0),
            "attempts": [
                {key: attempt.get(key) for key in
                 ("attempt_id", "status", "http_status", "error", "usage", "reasoning_tokens")}
                for attempt in result.get("attempts", [])
            ],
        })
        return result
    return run


def zero_call(*args, **kwargs):
    raise AssertionError("evidence_only attempted to invoke the model gateway")


def run_question(item, arm, rank, runtime, ledger, sources, dataset_id, neo4j=NEO4J):
    arm_root = ledger.parent
    started = time.perf_counter()
    events = []
    request = {"dataset_id": dataset_id, "question": item["question"], "kind": "search",
               "filters": {"answer_mode": arm}}
    cfg = {"database_url": f"sqlite:///{runtime / 'collector.sqlite3'}", "neo4j_uri": neo4j,
           "answer": {"timeout_seconds": 30, "max_output_tokens": 8192},
           "agent": {"reasoning_effort": "low", "max_steps": 6},
           "budget": {"mode": "provider_balance", "ledger_path": str(ledger)},
           "answer_output_root": arm_root / "answer", "query_output_root": arm_root / "queries",
           "query_mode": "cypher_subgraph", "agent_runner": model_runner(events)}
    before = snapshot(ledger)
    with redirect_stdout(io.StringIO()):
        if arm == "evidence_only":
            with patch.object(gateway, "run_request", side_effect=zero_call) as sentinel:
                started = time.perf_counter()
                result = query(request, config=cfg).model_dump(mode="json")
                elapsed = time.perf_counter() - started
                active = sentinel.call_count
        else:
            started = time.perf_counter()
            result = query(request, config=cfg).model_dump(mode="json")
            elapsed = time.perf_counter() - started
            active = 0
    after = snapshot(ledger)
    usage = result.get("usage") or {}
    trace = result.get("investigation_trace") or []
    requests = usage.get("new_requests", 0)
    ledger_delta = after["attempts"] - before["attempts"]
    cache_hits = sum(attempt["cache_hit"] for step in trace for attempt in step["model_attempts"])
    raw_artifact = (result.get("artifacts") or {}).get("query_run")
    if raw_artifact:
        result["artifacts"]["query_run"] = str(Path(raw_artifact).relative_to(runtime))
    return {
        "id": item["id"], "family": item["family"], "arm": arm, "pair_order": rank,
        "wall_seconds": round(elapsed, 6), "result": result, "gateway": events,
        "new_requests": requests, "ledger_before": before, "ledger_after": after,
        "ledger_delta": ledger_delta, "gateway_tripwire_calls": active, "answer_cache_hits": cache_hits,
        "isolation_ok": (before == after and not requests and not events and not active
                         if arm == "evidence_only" else requests >= 1
                         and ledger_delta == requests and not cache_hits),
        "citations": citation_audit(result, sources),
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "known_usage_attempts": usage.get("known_usage_attempts", 0),
        "charge_micro_cny": after["micro_cny"] - before["micro_cny"],
        "steps": len(trace), "tools": sum(len(step["tool_calls"]) for step in trace),
        "neo4j_paths": len(result.get("paths", [])),
    }


def blinding_packet(row, blind_id):
    result = row["result"]
    # Paths, timings, run IDs, and traces are deliberately absent from the packet.
    by_id = {e["evidence_id"]: e for e in result["evidence"]}
    rows = [e for e in row["citations"]["rows"] if e["valid"]]
    ids = list(dict.fromkeys(e["evidence_id"] for e in rows))
    labels = {eid: f"E{n}" for n, eid in enumerate(ids, 1)}
    visible = {
        label: {k: by_id[eid][k] for k in ("source_id", "url", "start", "end", "quote")}
        for eid, label in labels.items()
    }
    return {
        "blind_id": blind_id, "id": row["id"], "status": result["status"],
        "claims": [{"text": c["text"], "evidence": [labels[eid] for eid in c["evidence_ids"]
                                                    if eid in labels]} for c in result["claims"]],
        "gaps": [g for g in result["gaps"] if isinstance(g, str)],
        "lookup": [labels[eid] for eid in result.get("lookup_evidence_ids") or [] if eid in labels],
        "evidence": visible,
    }


def load_pool(dataset):
    paths = [dataset / "sources.jsonl", dataset / "git-evidence.jsonl"]
    sources = {}
    for path in paths:
        for row in read_jsonl(path):
            source_id = row["source_id"]
            if source_id in sources:
                raise ValueError(f"Repeated source ID: {source_id}")
            if hashlib.sha256(row["text"].encode("utf-8")).hexdigest() != row["text_sha256"]:
                raise ValueError(f"Frozen text hash mismatch: {source_id}")
            sources[source_id] = row
    return sources, {path.name: file_sha(path) for path in paths}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=list("ABCDEF"))
    parser.add_argument("--stage", choices=[2, 3], type=int, default=2)
    parser.add_argument("--attempt", default="first")
    parser.add_argument("--local", type=Path, default=WORKSPACE / ".local")
    args = parser.parse_args()
    if args.group == "F" and args.stage != 3:
        parser.error("F is a Stage 3 holdout")
    if not args.attempt.isascii() or not args.attempt.replace("-", "").isalnum():
        parser.error("attempt must be an ASCII identifier")
    local = args.local.resolve()
    lock_path = HERE / f"lock-{args.group}.json"
    questions = read(lock_path)["questions"]
    runtime = local / f"eval-stage{args.stage}"
    neo4j = STAGE3_NEO4J if args.stage == 3 else NEO4J
    group = runtime / args.attempt / args.group
    group.mkdir(parents=True, exist_ok=False)
    dataset = local / REPOS["blinker" if args.group == "E" else "itsdangerous"]
    sources, hashes = load_pool(dataset)
    dataset_id = read(dataset / "manifest.json")["dataset_id"]
    hashes["manifest.json"] = file_sha(dataset / "manifest.json")
    ledgers = {arm: group / arm / "usage.sqlite3" for arm in ARMS}
    for ledger in ledgers.values():
        BudgetLedger(ledger, None, provider_balance=True)
    initial = {arm: snapshot(ledger) for arm, ledger in ledgers.items()}
    order = []
    rows = []
    for index, item in enumerate(questions):
        arms = item["arms"][::(-1 if index % 2 else 1)]
        for rank, arm in enumerate(arms, 1):
            row = run_question(item, arm, rank, runtime, ledgers[arm], sources, dataset_id, neo4j)
            order.append([item["id"], arm])
            rows.append(row)
            write(group / arm / f"{item['id']}.json", row)
            print(f"{args.group} {len(rows)} runs saved", flush=True)
    final = {arm: snapshot(ledger) for arm, ledger in ledgers.items()}
    ids = [secrets.token_hex(8) for _ in rows]
    packets = [blinding_packet(row, bid) for bid, row in zip(ids, rows, strict=True)]
    random.SystemRandom().shuffle(packets)
    write(group / "arm-key.json", {bid: [r["id"], r["arm"]] for bid, r in zip(ids, rows, strict=True)})
    write(group / "blind.json", packets)
    write(group / "run.json", {
        "order": order, "dataset_id": dataset_id, "frozen_files_sha256": hashes,
        "lock_sha256": file_sha(lock_path), "neo4j_uri": neo4j,
        "arms": {arm: {"before": initial[arm], "after": final[arm]} for arm in ARMS},
        "status_counts": dict(Counter(row["result"]["status"] for row in rows)),
        "offline_ledger_unchanged": initial["evidence_only"] == final["evidence_only"],
        "all_isolated": all(r["isolation_ok"] for r in rows),
        "all_citations_valid": all(r["citations"]["checked"] == r["citations"]["valid"]
                                   and not r["citations"]["dangling_ids"] for r in rows),
    })


if __name__ == "__main__":
    main()
