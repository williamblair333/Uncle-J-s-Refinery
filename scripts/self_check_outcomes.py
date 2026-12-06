#!/usr/bin/env python3
"""Aggregate self-check responses by local prompt date without retaining text."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
import time

sys.dont_write_bytecode = True

from qf_weekly_digest import atomic_write, parse_timestamp, read_feed
from workaround_scan import _texts


PROMPT = "Self-check before stopping"
NOTHING = "Checked: nothing to correct"
CORRECTION = re.compile(r"\b(correction|corrected|was wrong|I said .* but|not backed)\b", re.I)


def parse_record(line):
    record = json.loads(line)
    if not isinstance(record, dict) or record.get("type") not in {"user", "assistant"}:
        return None
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    text = "\n".join(_texts(message.get("content")))
    if not text.strip():
        return None
    if record["type"] == "assistant":
        if NOTHING in text:
            return "nothing", None
        return ("corrections" if CORRECTION.search(text) else "unclear"), None
    if PROMPT in text:
        timestamp = parse_timestamp(record["timestamp"])
        return "prompt", datetime.fromtimestamp(timestamp).date()
    return None


def scan(projects, now, days):
    today = datetime.fromtimestamp(now).date()
    first_day = today - timedelta(days=days - 1)
    daily = defaultdict(Counter)
    for path in projects.glob("*/*.jsonl"):
        if path.stat().st_mtime < now - days * 86400:
            continue
        pending = None
        notes = []
        for record in read_feed(path, parse_record, "Transcript", notes):
            if record is None:
                continue
            kind, day = record
            if kind == "prompt":
                if pending is not None:
                    daily[pending]["unclear"] += 1
                pending = day if first_day <= day <= today else None
            elif pending is not None:
                daily[pending][kind] += 1
                pending = None
        if pending is not None:
            daily[pending]["unclear"] += 1
    return [
        dict(date=day.isoformat(), prompts=counts.total(), nothing=counts["nothing"],
             corrections=counts["corrections"], unclear=counts["unclear"])
        for day, counts in sorted(daily.items())
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=35)
    args = parser.parse_args(argv)
    if args.days < 1:
        parser.error("--days must be positive")
    root = Path(os.environ.get("QF_RL_ROOT") or Path(__file__).resolve().parents[1])
    home = Path(os.environ.get("QF_RL_HOME") or Path.home())
    try:
        now = float(os.environ.get("QF_RL_NOW", time.time()))
        rows = scan(home / ".claude/projects", now, args.days)
        output = root / "state/self-check-outcomes.jsonl"
        output.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(output, "".join(json.dumps(row) + "\n" for row in rows))
    except (OSError, ValueError, OverflowError):
        print("Self-check outcomes FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
