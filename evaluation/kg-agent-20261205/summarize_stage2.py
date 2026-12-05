"""Join sealed point decisions with arm keys and produce Stage 2 receipts."""

from __future__ import annotations

import argparse
import shutil
import statistics
from collections import Counter
from pathlib import Path

from historical import historical
from run_stage2 import ARMS, HERE, WORKSPACE, file_sha, read, write

SLOW_SECONDS = 15
GROUPS = "ABCDE"
SOURCE_REVISION = "361c2c6512d2db950a2a8af75890aae66a4c0483"


def measure(rows):
    return {
        "score": sum(row["score"] for row in rows), "maximum": sum(row["maximum"] for row in rows),
        "questions": len(rows),
        "median_s": round(statistics.median(row["wall_seconds"] for row in rows), 6),
        "mean_steps": round(statistics.mean(row["steps"] for row in rows), 6),
        "steps": sum(row["steps"] for row in rows),
        "tools": sum(row["tools"] for row in rows),
        "neo4j_paths": sum(row["neo4j_paths"] for row in rows),
        "tokens": sum(row["total_tokens"] for row in rows),
        "cny": sum(row["charge_micro_cny"] for row in rows) / 1_000_000,
        "requests": sum(row["new_requests"] for row in rows),
        "requests_with_usage": sum(row["known_usage_attempts"] for row in rows),
        "valid_citations": sum(row["valid_citations"] for row in rows),
        "checked_citations": sum(row["checked_citations"] for row in rows),
        "statuses": dict(Counter(row["status"] for row in rows)),
    }


def point_scores(line, packet, maximum, *, require_bound=False):
    bound = set(packet["lookup"]) | {label for claim in packet["claims"] for label in claim["evidence"]}
    cells = line.split("|")
    if len(cells) != maximum:
        raise ValueError(f"{packet['blind_id']} has incorrect number of decisions")
    grades = []
    for score, labels in (cell.split(":") for cell in cells):
        label_list = labels.split(",") if labels else []
        score = float(score)
        if score not in {0, .5, 1} or (score and not label_list):
            raise ValueError(f"{packet['blind_id']} invalid score or missing cited sources")
        if require_bound and not set(label_list) <= bound:
            raise ValueError(f"{packet['blind_id']} grade cites an unbound passage")
        grades.append({"score": score, "evidence": [
            {"blind_evidence": label, **{k: packet["evidence"][label][k]
                                        for k in ("source_id", "start", "end")}}
            for label in label_list]})
    return grades


def trace_row(raw):
    result = raw["result"]
    trace = result.get("investigation_trace") or []
    attempts = [(event, a) for event in raw["gateway"] for a in event["attempts"]]
    validation = [a["error"] for _, a in attempts if a["error"]]
    timeout = [a["error"] for _, a in attempts
               if a["http_status"] == 408 or "timeout" in (a["error"] or "").lower()]
    longest = max((event["duration_ms"] for event, _ in attempts), default=0)
    return {
        "gateway_ms": round(sum(event["duration_ms"] for event in raw["gateway"]), 3),
        "longest_gateway_ms": longest, "timeouts": timeout, "attempt_errors": validation,
        "tool_ms": round(sum(c["duration_ms"] for step in trace for c in step["tool_calls"]), 3),
        "rounds": [{"step": step["step"], "duration_ms": step["duration_ms"],
                    "summary": step["thought_summary"], "tools": step["tool_calls"]} for step in trace],
    }


def collect(group, runtime, out, attempt, *, require_bound=False):
    group_dir = runtime / attempt / group
    lock = HERE / f"lock-{group}.json"
    questions = {r["id"]: r for r in read(lock)["questions"]}
    grade_path = runtime / "grades" / f"{group}.tsv"
    if not grade_path.is_file():
        raise ValueError(f"Seal {group} grading before reading the arm key")
    decisions = {}
    for line in grade_path.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        bid, points, note = line.split("\t", maxsplit=2)
        if bid in decisions:
            raise ValueError(f"Duplicate blind decision for {bid}")
        decisions[bid] = (points, note)
    grade_sha = file_sha(grade_path)
    packet_list = read(group_dir / "blind.json")
    if set(decisions) != {r["blind_id"] for r in packet_list}:
        raise ValueError(f"Incomplete anonymous scoring for {group}")
    key = read(group_dir / "arm-key.json")
    run = read(group_dir / "run.json")
    if run["lock_sha256"] != file_sha(lock):
        raise ValueError(f"Question lock changed during {group}")
    receipts, compact, audits = [], [], []
    for packet in packet_list:
        bid = packet["blind_id"]
        qid, arm = key[bid]
        question = questions[qid]
        raw = read(group_dir / arm / f"{qid}.json")
        if packet["id"] != qid or raw["id"] != qid or arm not in question["arms"]:
            raise ValueError(f"Receipt, arm key or question lock mismatch for {qid}")
        maximum = len(question.get("points", question.get("rubric")))
        scoring, note = decisions[bid]
        points = point_scores(scoring, packet, maximum, require_bound=require_bound)
        for point, locked in zip(points, question.get("points", question.get("rubric")), strict=True):
            point["locked"] = locked
        row = {
            **{k: raw[k] for k in ("id", "family", "arm", "wall_seconds", "steps", "tools", "neo4j_paths",
                                    "new_requests", "known_usage_attempts", "charge_micro_cny",
                                    "prompt_tokens", "completion_tokens", "isolation_ok",
                                    "answer_cache_hits", "ledger_delta")},
            "group": group, "status": raw["result"]["status"],
            "score": sum(g["score"] for g in points), "maximum": maximum,
            "valid_citations": raw["citations"]["valid"], "checked_citations": raw["citations"]["checked"],
        }
        row["total_tokens"] = row["prompt_tokens"] + row["completion_tokens"]
        compact.append(row)
        timing = trace_row(raw)
        receipts.append({**row, "blind_id": bid, "points": points, "finding": note,
                         "slow": row["wall_seconds"] >= SLOW_SECONDS, "trace": timing})
        audits.append({"id": qid, "arm": arm, **raw["citations"]})
    if len({(x["id"], x["arm"]) for x in receipts}) != sum(len(q["arms"]) for q in questions.values()):
        raise ValueError(f"Missing or repeated first answer in {group}")
    receipts.sort(key=lambda r: (r["id"], r["arm"]))
    ordered_raw = [read(group_dir / arm / f"{qid}.json") for qid, arm in run["order"]]
    dest = out / group
    for filename in ("blind.json", "arm-key.json", "run.json"):
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(group_dir / filename, dest / filename)
    shutil.copyfile(grade_path, dest / "blind-scores.tsv")
    write(dest / "first-answers.json", ordered_raw)
    write(dest / "citation-audit.json", audits)
    write(dest / "pointwise-scores.json", {"blind_grades_sha256": grade_sha, "rows": receipts})
    return run, grade_sha, compact, receipts


def paired(rows):
    pairs = {}
    for row in rows:
        key = f'{row["group"]}/{row["id"]}'
        pairs.setdefault(key, {})[row["arm"]] = row["score"]
    counts = {"win": [], "tie": [], "loss": []}
    for key, pair in sorted(pairs.items()):
        delta = pair["kg_agent"] - pair["text_agent"]
        counts["win" if delta > 0 else "loss" if delta < 0 else "tie"].append(key)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempt", default="first")
    parser.add_argument("--local", type=Path, default=WORKSPACE / ".local")
    parser.add_argument("--out", type=Path, default=WORKSPACE / "实验记录" / "stage2-综合实测与消融")
    args = parser.parse_args()
    runtime = args.local / "eval-stage2"
    result = {
        "source_revision": SOURCE_REVISION, "model": "bailian/deepseek-v4.1-flash-1017",
        "settings": {"reasoning_effort": "low", "budget_mode": "provider_balance",
                     "timeout_per_request_s": 30, "slow_question_s": SLOW_SECONDS,
                     "max_tool_rounds": 6, "answer_max_output_tokens": 8192},
        "historical": list(historical()), "groups": {}, "by_family_D": {},
    }
    all_rows, all_details = [], []
    for group in GROUPS:
        run, grade_sha, rows, details = collect(group, runtime, args.out, args.attempt)
        all_rows.extend(rows)
        all_details.extend(details)
        for arm in ARMS:
            arm_rows = [r for r in rows if r["arm"] == arm]
            if not arm_rows:
                continue
            result["groups"].setdefault(group, {})[arm] = measure(arm_rows)
        section = result["groups"][group]
        section["audit"] = {k: run[k] for k in ("frozen_files_sha256", "lock_sha256", "dataset_id",
                                                "all_isolated", "all_citations_valid",
                                                "offline_ledger_unchanged")}
        section["audit"]["blind_grades_sha256"] = grade_sha
        if group in "BC":
            section["combined"] = measure(rows)
            section["audit"]["offline_before_after"] = run["arms"]["evidence_only"]
        if group == "D":
            for family in ("release", "trace", "diff"):
                family_rows = [r for r in rows if r["family"] == family]
                result["by_family_D"][family] = {
                    arm: measure([r for r in family_rows if r["arm"] == arm])
                    for arm in ARMS[:2]}
                result["by_family_D"][family]["paired"] = paired(family_rows)
        if group == "E":
            section["BL1–BL6"] = measure([r for r in rows if r["id"] not in {"BL7", "BL8"}])
            section["BL7–BL8"] = measure([r for r in rows if r["id"] in {"BL7", "BL8"}])
    for slice_ in ("A", "D", "AD"):
        rows = [r for r in all_rows if r["group"] in slice_]
        result.setdefault("ablation", {})[slice_] = {
            **{arm: measure([r for r in rows if r["arm"] == arm]) for arm in ARMS[:2]},
            **paired(rows),
        }
    result["per_question"] = sorted(all_rows, key=lambda r: (r["group"], r["id"], r["arm"]))
    result["totals"] = measure(all_rows)
    result["isolation"] = {"online_min_new_requests": min(
        r["new_requests"] for r in all_rows if r["arm"] != "evidence_only"),
        "offline_questions": sum(r["arm"] == "evidence_only" for r in all_rows),
        "all_questions_isolated": all(r["isolation_ok"] for r in all_rows)}
    anomalies = [r for r in all_details if r["score"] < r["maximum"] or r["slow"] or r["trace"]["timeouts"]]
    write(args.out / "失分与延迟诊断.json", anomalies)
    write(args.out / "summary.json", result)
    write(HERE / "summary.json", result)


if __name__ == "__main__":
    main()
