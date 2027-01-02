#!/usr/bin/env python3
"""Evaluate QF rate limits over seven days and the preceding four weeks."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from fractions import Fraction
from functools import partial
import json
from math import ceil
import os
from pathlib import Path
import shlex
from statistics import median
import subprocess
import sys
import time

sys.dont_write_bytecode = True

from qf_switch import is_off
from qf_weekly_digest import (NA, atomic_write, call_alert, feed_unavailable, hook_log_paths,
                              install_cron, iso_week, locked, parse_delegate,
                              parse_hook, read_feed, read_lines, read_rotated)


WEEK_SECONDS = 7 * 24 * 60 * 60
FLOORS = {"codex": Fraction(90, 100), "local": Fraction(80, 100), "heretic": Fraction(80, 100)}
SOURCES = {
    "L1": "state/delegate.jsonl",
    "L2": "state/delegate.jsonl",
    "L3": "state/hook-blocks.log",
    "L4": "state/hook-blocks.log",
    "L5": "state/self-check-outcomes.jsonl",
}
PAGING = {"L2", "L4"}


class CorruptFeed(Exception):
    pass


def load_feed(root, source, parse):
    notes, stats = [], Counter()
    path = root / source
    # Hook-log archives are passed in one by one (hook_log_paths); a jsonl feed brings its own rotation archives.
    reader = read_feed if path.name.startswith("hook-blocks.log") else read_rotated
    rows = list(reader(path, parse, path.name, notes, stats=stats))
    if stats["invalid"] * 10 > stats["lines"]:
        raise CorruptFeed(path.name)
    return None if feed_unavailable(notes, 0) else rows


def parse_outcomes(line):
    row = json.loads(line)
    day = date.fromisoformat(row["date"])
    prompts, nothing, corrections, unclear = (row[key] for key in
                                              ("prompts", "nothing", "corrections", "unclear"))
    if (any(type(n) is not int or n < 0 for n in (prompts, nothing, corrections, unclear))
            or prompts != nothing + corrections + unclear):
        raise ValueError
    return day, prompts, corrections


def result(limit, name, current=None, reference=None, crossed=False, **counts):
    return dict(limit=limit, name=name, current=current, reference=reference, crossed=crossed, **counts)


def rate(successes, total):
    return Fraction(successes, total) if total else None


def numeric(value):
    return None if value is None else float(value)


def delegation(rows, now):
    recent, prior = defaultdict(list), defaultdict(Counter)
    cutoff = now - WEEK_SECONDS
    for ts, backend, ok, status_error in rows:
        if cutoff <= ts <= now:
            recent[backend].append((ts, ok, status_error))
        elif now - 5 * WEEK_SECONDS <= ts < cutoff:
            prior[backend][ok] += 1
    for backend in sorted(recent.keys() | prior.keys()):
        calls = recent[backend]
        successes = sum(ok for _, ok, _ in calls)
        baseline = prior[backend]
        current = rate(successes, len(calls))
        reference = rate(baseline[True], baseline.total())
        floor = FLOORS.get(backend)
        crossed = len(calls) >= 20 and (
            (reference is not None and current <= reference - Fraction(20, 100))
            or (floor is not None and current < floor)
        )
        yield result("L1", backend, numeric(current), numeric(reference), crossed,
                     calls=len(calls), successes=successes, prior_calls=baseline.total(),
                     prior_successes=baseline[True], floor=numeric(floor))
        longest = run = 0
        for _, _, status_error in sorted(calls, key=lambda call: call[0]):
            run = run + 1 if status_error else 0
            longest = max(longest, run)
        # Page on the streak that is still going (it ends at the backend's latest call): a login or quota
        # outage that has already recovered needs no action from William. `run` is that trailing streak.
        yield result("L2", backend, run, 5, run >= 5, longest_in_7_days=longest)


def guards(rows, now):
    blocks, events = defaultdict(Counter), defaultdict(Counter)
    for ts, status, guard in rows:
        if not now - 5 * WEEK_SECONDS <= ts <= now:
            continue
        # Bucket zero includes the lower boundary of the current window.
        bucket = max(0, ceil((now - ts) / WEEK_SECONDS) - 1)
        events[guard][bucket] += 1
        blocks[guard][bucket] += status == "BLOCKED"
    for guard in sorted(events):
        current = blocks[guard][0]
        reference = median(blocks[guard][week] for week in range(1, 5))
        yield result("L3", guard, current, reference,
                     reference >= 5 and current >= max(50, 2 * reference))
        current = events[guard][0]
        reference = median(events[guard][week] for week in range(1, 5))
        yield result("L4", guard, current, reference, current == 0 and reference >= 10)


def self_checks(rows, today, validated):
    recent_prompts = prior_prompts = recent_corrections = prior_corrections = 0
    for day, prompts, corrections in rows:
        age = (today - day).days
        if 0 <= age < 7:
            recent_prompts += prompts
            recent_corrections += corrections
        elif 7 <= age < 35:
            prior_prompts += prompts
            prior_corrections += corrections
    current = rate(recent_corrections, recent_prompts)
    reference = rate(prior_corrections, prior_prompts)
    crossed = (recent_prompts >= 50 and reference is not None
               and current >= reference + Fraction(15, 100))
    return result("L5", "self-check", numeric(current), numeric(reference), crossed,
                  prompts=recent_prompts, corrections=recent_corrections,
                  prior_prompts=prior_prompts, prior_corrections=prior_corrections,
                  validated=validated)


def evaluate(root, now, today):
    delegates = load_feed(root, SOURCES["L1"], partial(parse_delegate, include_status_error=True))
    hooks = []
    for path in hook_log_paths(root):
        hooks.extend(load_feed(root, path.relative_to(root), parse_hook) or [])
    outcomes = load_feed(root, SOURCES["L5"], parse_outcomes)
    validated = (root / "state/self-check-classifier-validated").is_file()
    rows = [*delegation(delegates or [], now), *guards(hooks, now)]
    rows.append(self_checks(outcomes or [], today, validated))
    for limit in SOURCES:
        if not any(row["limit"] == limit for row in rows):
            rows.append(result(limit, "-"))
    return sorted(rows, key=lambda row: (row["limit"], row["name"]))


def numbers(row):
    current, reference = row["current"], row["reference"]
    if current is None:
        return NA
    limit = row["limit"]
    if limit in {"L1", "L5"}:
        prior = f"{reference:.1%}" if reference is not None else "N/A"
        text = f"{current:.1%} in 7 days (prior 28 days {prior})"
        if limit == "L1" and row["floor"] is not None:
            text += f", floor {row['floor']:.0%}"
        return text
    if limit == "L2":
        return f"{current} consecutive status ERROR (threshold {reference})"
    unit = "blocks" if limit == "L3" else "events"
    return f"{current} {unit} in 7 days (prior weekly median {reference:g})"


def assessment(row):
    text = numbers(row)
    if row["limit"] == "L5" and not row["validated"]:
        text += " (unvalidated classifier)"
    return text


def send(root, home, message):
    alert = os.environ.get("QF_RL_ALERT") or str(root / "scripts/qf-alert.sh")
    try:
        response = call_alert(root, home, alert, message)
        sent = response.returncode == 0 and "SENT" in response.stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        sent = False
    print("SENT" if sent else "FAIL alert")
    return sent


def record_run(root, home, out, now):
    today = datetime.fromtimestamp(now).date()
    week = iso_week(today)
    with locked(out / ".run.lock"):
        rows = evaluate(root, now, today)
        marker = root / "state/qf-rate-limits-sent.txt"
        backlog = root / "state/qf-rate-limits-backlog.md"
        sent = read_lines(marker)
        existing = read_lines(backlog)
        backlog_keys = {line[6:].partition(": ")[0] for line in existing
                        if line.startswith(("- [ ] ", "- [x] ", "- [X] "))}
        added = []
        success = True
        for row in rows:
            if not row["crossed"]:
                continue
            limit, name = row["limit"], row["name"]
            key = f"{week} {limit} {name}"
            source = SOURCES[limit]
            if limit in PAGING:
                if key not in sent:
                    if send(root, home, f"QF limit {limit}: {name} {numbers(row)}. Log: {source}"):
                        sent.append(key)
                        atomic_write(marker, "\n".join(sent) + "\n")
                    else:
                        success = False
            else:
                prefix = f"- [ ] {key}"
                if key not in backlog_keys:
                    added.append(f"{prefix}: {assessment(row)} (source: {source})")
        if added:
            atomic_write(backlog, "\n".join(existing + added) + "\n")
        atomic_write(out / "latest.json", json.dumps(dict(week=week, limits=rows), indent=2) + "\n")
        return 0 if success else 1


def cron_line(root):
    script, log = (shlex.quote(str(root / path)).replace("%", r"\%") for path in
                   ("scripts/qf_rate_limits.py", "state/qf-rate-limits.log"))
    return (f"20 6 * * * PATH=/usr/local/bin:/usr/bin:/bin python3 {script} "
            f">> {log} 2>&1 # qf-rate-limits")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--print-cron", action="store_true")
    mode.add_argument("--install-cron", action="store_true")
    args = parser.parse_args(argv)
    root = Path(os.environ.get("QF_RL_ROOT") or Path(__file__).resolve().parents[1]).resolve()
    home = Path(os.environ.get("QF_RL_HOME") or Path.home()).resolve()
    try:
        if args.print_cron:
            print(cron_line(root))
            return 0
        if args.install_cron:
            install_cron(cron_line(root), "qf-rate-limits")
            return 0
        now = float(os.environ.get("QF_RL_NOW", time.time()))
        if args.check:
            rows = evaluate(root, now, datetime.fromtimestamp(now).date())
            print("| Limit | Name | Counts | Crossed |")
            print("| --- | --- | --- | --- |")
            for row in rows:
                crossed = "yes" if row["crossed"] else "-"
                print(f"| {row['limit']} | {row['name']} | {assessment(row)} | {crossed} |")
            return 0
        if is_off("qf-rate-limits", root):
            print("switched off by state/disabled-features (qf-rate-limits)")
            return 0
        out = root / "state/qf-rate-limits"
        out.mkdir(parents=True, exist_ok=True)
        return record_run(root, home, out, now)
    except CorruptFeed as error:
        message = f"QF rate limits FAILED: {error}"
        print(message, file=sys.stderr)
        if not args.check:
            send(root, home, message)
    except (OSError, ValueError, OverflowError, subprocess.SubprocessError) as error:
        message = f"QF rate limits FAILED: {type(error).__name__}"  # the type only: its text can hold a feed's content
        print(message, file=sys.stderr)
        if not (args.check or args.print_cron or args.install_cron):
            send(root, home, message)
    return 1


if __name__ == "__main__":
    sys.exit(main())
