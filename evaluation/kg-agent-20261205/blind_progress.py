"""Generate scoreable anonymous packets from completed pairs during a long run."""

import argparse
import random
from pathlib import Path

from run_stage2 import blinding_packet, gateway, read, write


def identity(packet):
    return gateway.digest({k: v for k, v in packet.items() if k != "blind_id"})[:24]


def partial(group, output):
    by_id = {}
    for arm in ("kg_agent", "text_agent"):
        for path in (group / arm).glob("*.json"):
            row = read(path)
            packet = blinding_packet(row, "")
            packet["blind_id"] = identity(packet)
            by_id.setdefault(packet["id"], []).append(packet)
    packets = [packet for pair in by_id.values() if len(pair) == 2 for packet in pair]
    random.SystemRandom().shuffle(packets)
    write(output, packets)


def reconcile(final, scores):
    content_ids = {identity(packet): packet["blind_id"] for packet in read(final)}
    for line in scores.read_text(encoding="utf-8").splitlines():
        bid, other = line.split("\t", maxsplit=1)
        print(content_ids.get(bid, bid) + "\t" + other)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["partial", "reconcile"])
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    if args.mode == "partial":
        partial(args.source, args.target)
    else:
        reconcile(args.source, args.target)


if __name__ == "__main__":
    main()
