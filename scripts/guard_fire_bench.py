#!/usr/bin/env python3
"""Report-only replay bench for PreToolUse guards on real fires (STANDARDS behaviour-bench-per-hook).

  guard_fire_bench.py rate   [--days 14]                         fires per guard / tool calls it watches
  guard_fire_bench.py sample --out FILE [--per-guard 25] [--seed N] [--days 14]
                                                                 real fires joined to transcripts, for blind labelling
  guard_fire_bench.py score  --labels FILE                       TRUE/FALSE/UNSURE per guard, false-hit share + 95% CI

Reads state/hook-blocks.log with its rotated archives, and ~/.claude/projects/*/*.jsonl. Writes only --out (0600; it holds session excerpts,
so keep it outside the repo). Changes no hook.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workaround_seq_report as wsr  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "state" / "hook-blocks.log"
PROJECTS = Path.home() / ".claude" / "projects"
# The tool calls each guard sees (its PreToolUse matcher), the denominator for its fire rate.
WATCHES = {
    "grep-guard": {"Bash"},
    "surface-write-guard": {"Bash"},
    "edit-surface-guard": {"Edit", "Write"},  # registered matcher: Edit|Write
    "stall-guard": {"Bash"},
    "credential-guard": None,  # every tool
}
CUT = 600  # chars kept per call in a sample, so a labeller sees the command without whole files


def fires(log: Path, since: float) -> Counter:
    out: Counter = Counter()
    for line in wsr.log_lines(log):
        m = wsr._BLOCK_LOG_RE.match(line.rstrip("\n"))
        if not m:
            continue
        ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        if ts >= since:
            out[m.group(2)] += 1
    return out


def log_gap(log: Path, since: float) -> str:
    """A warning when the log starts later than the window asked for: its counts are then too low."""
    for line in wsr.log_lines(log):
        m = wsr._BLOCK_LOG_RE.match(line.rstrip("\n"))
        if m:
            start = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
            return f"WARNING: the log starts at {m.group(1)}, later than the window: these are too low" if start > since else ""
    return f"WARNING: no refusals found in {log} or its archives"


def tool_calls(projects: Path, since: float) -> Counter:
    out: Counter = Counter()
    for path in projects.glob("*/*.jsonl"):
        try:
            if path.stat().st_mtime < since:
                continue
            f = path.open(encoding="utf-8", errors="replace")
        except OSError:
            continue
        with f:
            for line in f:
                if '"tool_use"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                ts = wsr._parse_iso_ts(entry.get("timestamp"))
                if ts is None or ts < since:
                    continue
                for blk in (entry.get("message") or {}).get("content") or []:
                    if isinstance(blk, dict) and blk.get("type") == "tool_use":
                        out[blk.get("name", "")] += 1
    return out


def rate_table(fire_counts: Counter, calls: Counter) -> list[dict]:
    rows = []
    for guard, tools in WATCHES.items():
        watched = sum(calls.values()) if tools is None else sum(calls[t] for t in tools)
        rows.append({"guard": guard, "fires": fire_counts[guard], "watched_calls": watched,
                     "fire_rate": fire_counts[guard] / watched if watched else None})
    return rows


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def score(labels: list[dict]) -> list[dict]:
    by: dict[str, Counter] = defaultdict(Counter)
    after: dict[str, Counter] = defaultdict(Counter)
    for r in labels:
        by[r["guard"]][r["label"]] += 1
        if r.get("after"):
            after[r["guard"]][r["after"]] += 1
    rows = []
    for guard in sorted(by):
        c = by[guard]
        decided = c["TRUE"] + c["FALSE"]
        lo, hi = wilson(c["FALSE"], decided)
        rows.append({"guard": guard, "true": c["TRUE"], "false": c["FALSE"], "unsure": c["UNSURE"],
                     "false_share": c["FALSE"] / decided if decided else None, "ci95": (lo, hi),
                     "after": dict(after[guard])})
    return rows


def _squash(text: str) -> str:
    return " ".join(text.replace("\\n", " ").replace('\\"', '"').split())


def joined_ok(event: dict) -> bool:
    """True when the transcript call the replay joined is the call the log line names.

    The replay joins a log line to the tool_result with a block marker nearest in time, which can be another guard's
    block. The log's detail ("project" in the event: file=<path> or cmd=<command>) says which call it really was.
    """
    detail = event.get("project") or ""
    blocked = event.get("blocked") or ""
    if detail.startswith("file="):
        return bool(detail[5:]) and detail[5:] in blocked
    if "cmd=" in detail:  # surface-write-guard puts a reason word first: "bash-writes-surface cmd=..."
        want = _squash(detail.split("cmd=", 1)[1])[:40]
        have = _squash(wsr._bash_command(blocked) or blocked)
        return bool(want) and want in have
    if detail.startswith("tool=") and " match=" in detail:  # credential-guard names the tool and the matched text
        tool, want = detail[5:].split(" match=", 1)
        return bool(want) and blocked.startswith(tool + ":") and want in blocked
    return False


def join_report(events: list[dict]) -> dict[str, tuple[int, int]]:
    """Per guard: (events whose join checks out, all joined events)."""
    out: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for e in events:
        if e["guard"] in WATCHES:
            out[e["guard"]][1] += 1
            out[e["guard"]][0] += joined_ok(e)
    return {g: (ok, n) for g, (ok, n) in out.items()}


def sample(per_guard: int, seed: int, days: int, out: Path, log: Path = LOG) -> Counter:
    events = wsr.build_replay_events(log, PROJECTS, days=days)
    for guard, (ok, n) in sorted(join_report(events).items()):
        print(f"{guard}: join checks out on {ok} of {n} replayed fires")
    pool: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        if e["guard"] in WATCHES and joined_ok(e):
            pool[e["guard"]].append(e)
    rng = random.Random(seed)
    picked: list[dict] = []
    for guard in sorted(pool):
        group = sorted(pool[guard], key=lambda e: e["id"])
        rng.shuffle(group)
        picked += group[:per_guard]
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        for i, e in enumerate(picked, 1):
            f.write(json.dumps({
                "id": f"G{i:03d}", "guard": e["guard"], "ts": e["ts"],
                "blocked": wsr.mask(e["blocked"])[:CUT],
                "next_calls": [wsr.mask(c)[:CUT] for c in e["next_calls"]],
                "assistant_text": [wsr.mask(t)[:CUT] for t in e["assistant_text"]][:6],
            }) + "\n")
    return Counter(e["guard"] for e in picked)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rate")
    r.add_argument("--days", type=int, default=14)
    s = sub.add_parser("sample")
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--per-guard", type=int, default=25)
    s.add_argument("--seed", type=int, default=612061206)
    s.add_argument("--days", type=int, default=14)
    c = sub.add_parser("score")
    c.add_argument("--labels", type=Path, required=True)
    for p in (r, s):
        p.add_argument("--log", type=Path, default=LOG, help="hook-blocks.log (a worktree has no state/)")
    a = ap.parse_args(argv)

    if a.cmd == "rate":
        since = datetime.now().timestamp() - a.days * 86400
        if gap := log_gap(a.log, since):
            print(gap, file=sys.stderr)
        print(f"| Guard | Fires ({a.days} d) | Calls it watches | Fire rate |\n|---|---:|---:|---:|")
        for row in rate_table(fires(a.log, since), tool_calls(PROJECTS, since)):
            rate = f"{row['fire_rate']:.1%}" if row["fire_rate"] is not None else "n/a"
            print(f"| {row['guard']} | {row['fires']} | {row['watched_calls']} | {rate} |")
        return 0
    if a.cmd == "sample":
        if (ROOT in a.out.resolve().parents):
            print("refusing to write session excerpts inside the repo", file=sys.stderr)
            return 2
        for guard, n in sorted(sample(a.per_guard, a.seed, a.days, a.out, a.log).items()):
            print(f"{guard}: {n}")
        return 0
    labels = [json.loads(line) for line in a.labels.read_text().splitlines() if line.strip()]
    print("| Guard | TRUE | FALSE | UNSURE | False-hit share (95% CI) | After the block |\n|---|---:|---:|---:|---|---|")
    for row in score(labels):
        share = (f"{row['false_share']:.0%} ({row['ci95'][0]:.0%}–{row['ci95'][1]:.0%})"
                 if row["false_share"] is not None else "n/a")
        after = ", ".join(f"{k} {v}" for k, v in sorted(row["after"].items()))
        print(f"| {row['guard']} | {row['true']} | {row['false']} | {row['unsure']} | {share} | {after} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
