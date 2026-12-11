#!/usr/bin/env python3
"""Replay recent Claude Code tool calls through the invention guard."""

import argparse
from collections import Counter
import importlib.util
import json
import math
import os
from pathlib import Path
import random
from statistics import median
import subprocess
import sys
import time

HOOK = Path(__file__).resolve().parents[1] / "hooks/guardrails/invention-guard.py"


def transcript_calls(projects, cutoff):
    for path in sorted(projects.rglob("*.jsonl")):
        try:
            if path.stat().st_mtime < cutoff:
                continue
            with path.open(encoding="utf-8", errors="replace") as transcript:
                for line in transcript:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(record, dict) or record.get("type") != "assistant":
                        continue
                    message = record.get("message")
                    content = message.get("content") if isinstance(message, dict) else None
                    if not isinstance(content, list):
                        continue
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "tool_use":
                            yield {
                                "tool_name": block.get("name"),
                                "tool_input": block.get("input"),
                                "cwd": record.get("cwd"),
                            }
        except OSError as error:
            print(f"Skipped transcript {path}: {error}", file=sys.stderr)


def timed_subprocesses(sample, roots_file):
    times = []
    failures = 0
    env = {**os.environ, "INVENTION_ROOTS_FILE": str(roots_file)}
    for payload in sample:
        stdin = json.dumps(payload)
        start = time.perf_counter()
        try:
            result = subprocess.run(
                [sys.executable, str(HOOK)], input=stdin, text=True,
                capture_output=True, env=env, timeout=5,
            )
            if result.returncode:
                failures += 1
            else:
                times.append((time.perf_counter() - start) * 1000)
        except (OSError, subprocess.TimeoutExpired):
            failures += 1
    if times:
        p95 = sorted(times)[math.ceil(len(times) * 0.95) - 1]
        print(f"Subprocess latency (n={len(times)}): p50={median(times):.2f} ms p95={p95:.2f} ms")
    else:
        print("Subprocess latency (n=0): unavailable")
    if failures:
        print(f"Subprocess failures: {failures}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--projects-root", type=Path, default=Path("~/.claude/projects"))
    args = parser.parse_args()

    spec = importlib.util.spec_from_file_location("invention_guard", HOOK)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    try:
        roots = guard.load_roots(guard.ROOTS_FILE)
    except (OSError, UnicodeError) as error:
        print(f"Could not read roots: {error}", file=sys.stderr)
        roots = guard.ROOTS_FILE

    projects = args.projects_root.expanduser()
    if not projects.is_dir():
        print(f"Transcript directory unavailable: {projects}")
    tools = Counter()
    denies = Counter()
    examples = []
    sample = []
    randomizer = random.Random(0)
    cutoff = time.time() - args.days * 86400
    for count, payload in enumerate(transcript_calls(projects, cutoff), 1):
        name = payload["tool_name"]
        tool = name if isinstance(name, str) and name else "<missing>"
        tools[tool] += 1
        denied, rule, reason = guard.decide(payload, roots)
        if denied:
            denies[rule] += 1
            if len(examples) < 20:
                matched = reason.split(" matched: ", 1)[-1] if rule != "parse" else ""
                examples.append((tool, rule, matched[:120]))
        if len(sample) < 200:
            sample.append(payload)
        else:
            slot = randomizer.randrange(count)
            if slot < len(sample):
                sample[slot] = payload

    print(f"Total calls: {sum(tools.values())}")
    print(f"Calls by tool_name: {json.dumps(dict(sorted(tools.items())))}")
    print(f"Denies by rule: {json.dumps(dict(sorted(denies.items())))}")
    print(f"First {len(examples)} denies:")
    for tool, rule, matched in examples:
        print(f"  {tool} {rule} {json.dumps(matched)}")
    timed_subprocesses(sample, guard.ROOTS_FILE)


if __name__ == "__main__":
    main()
