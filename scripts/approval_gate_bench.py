#!/usr/bin/env python3
"""Stream Claude transcripts and report approval-gate decisions with optional trigger samples."""

import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import random
import runpy
import sys

GATE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "hooks/guardrails/approval-gate.py"))
RULES = ("A-william-line", "A-phrase", "B", "C")


def replay(paths, sample_size=None):
    counts = Counter()
    samples = defaultdict(list)
    transcript_counts = defaultdict(Counter)
    skipped = 0
    total = 0
    capacity = 5 if sample_size is None else sample_size
    for path in paths:
        turn = GATE["TurnRules"]()
        try:
            with path.open(encoding="utf-8", errors="replace") as transcript:
                for line_number, line in enumerate(transcript, 1):
                    if not line.strip():
                        continue
                    try:
                        entry = json.loads(line)
                        turn.consume(entry)
                    except (ValueError, TypeError, AttributeError):
                        skipped += 1
                        continue
                    content = (entry.get("message") or {}).get("content")
                    if entry.get("type") != "assistant" or not isinstance(content, list):
                        continue
                    for call in content:
                        if not isinstance(call, dict) or call.get("type") != "tool_use":
                            continue
                        tool, inputs = call.get("name"), call.get("input", {})
                        if not isinstance(tool, str) or not isinstance(inputs, dict):
                            skipped += 1
                            continue
                        if not GATE["is_mutation"](tool, inputs):
                            continue
                        total += 1
                        for rule, trigger in turn.rules.items():
                            counts[rule] += 1
                            if sample_size is not None:
                                transcript_counts[rule][path] += 1
                            sample = (path, line_number, trigger if sample_size is not None else None)
                            bucket = samples[rule]
                            if len(bucket) < capacity:
                                bucket.append(sample)
                            elif sample_size:
                                index = random.randrange(counts[rule])
                                if index < capacity:
                                    bucket[index] = sample
        except OSError:
            skipped += 1
    return counts, samples, transcript_counts, skipped, total


def print_samples(samples, output, include_rule=False):
    for rule in RULES:
        for path, line, trigger in samples[rule]:
            prefix = f"{rule} " if include_rule else "  "
            print(f"{prefix}{path}:{line}", file=output)
            if trigger is not None:
                print(json.dumps(trigger, ensure_ascii=False), file=output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", nargs="*", type=Path)
    parser.add_argument("--sample", type=int, metavar="N", help="random hits to sample per rule")
    parser.add_argument("--sample-out", type=Path,
                        help="write sampled hits to this file (default: ./approval-gate-samples.txt)")
    args = parser.parse_args()
    if args.sample is not None and args.sample < 0:
        parser.error("--sample must be nonnegative")
    if args.sample_out and args.sample is None:
        parser.error("--sample-out requires --sample")
    paths = args.transcript or (Path.home() / ".claude" / "projects").glob("*/*.jsonl")
    counts, samples, transcript_counts, skipped, total = replay(paths, args.sample)
    print("Would-block calls by rule (overlaps counted; unlabeled replay)")
    for rule in RULES:
        print(f"{rule}: {counts[rule]}")
    print(f"Total write/exec calls replayed: {total}")
    print(f"Unreadable files or malformed entries skipped: {skipped}")
    if args.sample is not None:
        for rule in RULES:
            print(f"Top transcripts for {rule}")
            for path, count in transcript_counts[rule].most_common(10):
                print(f"  {path}: {count}")
        sample_path = args.sample_out or Path("approval-gate-samples.txt")
        fd = os.open(sample_path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            os.fchmod(output.fileno(), 0o600)
            print_samples(samples, output, include_rule=True)
        print(f"Samples written to: {sample_path}")
    else:
        print_samples(samples, sys.stdout)


if __name__ == "__main__":
    main()
