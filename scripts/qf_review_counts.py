#!/usr/bin/env python3
"""Counts-only summary of the Stage 2 review quota ledger, for the weekly digest (QF f7, PLAN 4.4).

The ledger (review-quota.jsonl) lives in a ci-qfgate-only 0700 directory on purpose: bill's processes can't read or
write it. This script runs as ci-qfgate, from a root-owned copy installed by the QF sudo step. It reads the ledger
read-only and writes one JSON file that bill can read. That file holds only counts per UTC day, gate and reviewer, plus
the number of unreadable lines. Repo names, PR numbers, heads and models never leave the ledger.

    qf_review_counts.py LEDGER OUT [--days N]

Exit 0 on success, and when the ledger doesn't exist yet (all counts zero, "ledger_present": false). Exit 1 if the
ledger can't be read or OUT can't be written. OUT is replaced atomically (temp file in the same folder, then rename)
with mode 0644.
"""
import argparse
import json
import math
import os
import sys
import tempfile
import time
from datetime import datetime, timezone

GATES = ("design", "adversarial")
REVIEWERS = ("local", "cloud")
SCHEMA = 1


def summarize(lines, now, days):
    """Counts from ledger lines (bytes). Only entries from the last `days` UTC days count."""
    cutoff = now - days * 86400
    out = {}
    unreadable = 0
    for raw in lines:
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw.decode("utf-8"))
            ts, gate, reviewer = entry["ts"], entry["gate"], entry["reviewer"]
            if (type(ts) not in (int, float) or not math.isfinite(ts)
                    or gate not in GATES or reviewer not in REVIEWERS):
                raise ValueError
        except (ValueError, KeyError, TypeError, UnicodeDecodeError, RecursionError):
            unreadable += 1
            continue
        if ts < cutoff or ts > now + 300:
            continue
        day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
        bucket = out.setdefault(day, {g: {r: 0 for r in REVIEWERS} for g in GATES})
        bucket[gate][reviewer] += 1
    return {"schema": SCHEMA, "generated": int(now), "days_covered": days,
            "unreadable_lines": unreadable, "days": dict(sorted(out.items()))}


def write_atomic(path, data):
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".counts-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            json.dump(data, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ledger")
    parser.add_argument("out")
    parser.add_argument("--days", type=int, default=35)
    args = parser.parse_args(argv)
    if not 1 <= args.days <= 366:
        parser.error("--days must be 1-366")
    present = True
    try:
        with open(args.ledger, "rb") as ledger:
            lines = ledger.readlines()
    except FileNotFoundError:
        present, lines = False, []
    except OSError as error:
        print(f"FAIL cannot read ledger: {error.strerror}", file=sys.stderr)
        return 1
    data = summarize(lines, time.time(), args.days)
    data["ledger_present"] = present
    try:
        write_atomic(args.out, data)
    except OSError as error:
        print(f"FAIL cannot write {args.out}: {error.strerror}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
