#!/usr/bin/env python3
"""Record actual timed build work. This never advances or resets the clock."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("status", "record", "finish"))
    parser.add_argument("--action")
    parser.add_argument("--receipt", action="append", default=[])
    args = parser.parse_args()
    if args.command != "status" and not args.action:
        parser.error("Describe the actual completed action with --action")
    receipt_hashes = {}
    for value in args.receipt:
        receipt_path = Path(value)
        if not receipt_path.is_absolute():
            receipt_path = ROOT / receipt_path
        if not receipt_path.is_file():
            parser.error(f"Receipt does not exist: {value}")
        receipt_hashes[value] = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
    path = ROOT / "evidence" / "build-clock.json"
    clock = json.loads(path.read_text())
    now = datetime.now(timezone.utc)
    elapsed = time.time() - clock["started_epoch"]
    phase = min(3, int(elapsed // (4 * 3600)) + 1)
    event = {"at_utc": now.isoformat(), "elapsed_seconds": round(elapsed, 3), "phase": phase,
             "action": args.action or args.command, "receipts": args.receipt,
             "receipt_sha256": receipt_hashes}
    if args.command == "finish":
        if elapsed < clock["required_seconds"]:
            parser.error(f"Only {elapsed:.1f} actual seconds elapsed. Required: {clock['required_seconds']}.")
        clock.update(state="timed_work_finished", finished_at_utc=now.isoformat(), actual_elapsed_seconds=round(elapsed, 3),
                     final_receipts=args.receipt)
        path.write_text(json.dumps(clock, indent=2) + "\n")
    if args.command != "status":
        with (ROOT / "evidence" / "work-log.ndjson").open("a") as out:
            out.write(json.dumps(event) + "\n")
    print(json.dumps({**event, "earliest_finish_at_utc": clock["earliest_finish_at_utc"],
                      "remaining_seconds": max(0, round(clock["required_seconds"] - elapsed, 3)), "state": clock["state"]}, indent=2))


if __name__ == "__main__":
    main()
