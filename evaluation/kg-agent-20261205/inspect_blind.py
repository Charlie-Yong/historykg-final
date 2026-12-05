"""Print blind first answers and selected exact lines for navigation during grading."""

import argparse
import re
from pathlib import Path

from run_stage2 import read

KEY_LINES = re.compile(
    r'(?:^\s*"(?:(?:created|published|merged)_at|merged|merge_commit_sha|state|'
    r'closingIssuesReferences|draft|prerelease|tag_name|number|title)"\s*:'
    r'|^[-+@]|^官方 PR|核对冻结的|包含 [0-9a-f]{40}|'
    r'def (?:send|connect)|WeakNamespace|pip-compile-multi|SignatureExpired|'
    r'OverflowError|BadTimeSignature|return_header|SPDX|Cargo|Flit|statement)', re.I
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("question_ids", nargs="*")
    parser.add_argument("--evidence", action="store_true")
    args = parser.parse_args()
    for row in sorted(read(args.packet), key=lambda r: r["id"]):
        if args.question_ids and row["id"] not in args.question_ids:
            continue
        print(f'\n{row["id"]} {row["blind_id"]} {row["status"]}')
        for c in row["claims"]:
            print(c["text"], "[" + ",".join(c["evidence"]) + "]")
        for gap in row["gaps"]:
            print("GAP", gap)
        if args.evidence:
            labels = set(row["lookup"]) | {eid for c in row["claims"] for eid in c["evidence"]}
            for key, item in row["evidence"].items():
                if key not in labels:
                    continue
                q = item["quote"]
                if len(q) > 1150:
                    lines = [l[:240] for l in q.splitlines() if KEY_LINES.search(l)]
                    q = ("\n".join(lines) or q)[:1600]
                print(key, item["url"], q.replace("\n", " ↵ "))


if __name__ == "__main__":
    main()
