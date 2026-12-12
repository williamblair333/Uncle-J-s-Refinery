#!/usr/bin/env python3
"""Replay recent Claude Code tool calls through the action guard and count denies.

    python3 scripts/action_guard_bench.py --days 7

Prints counts by rule and the top (rule, tool, matched, lab|other) rows. It never prints command text:
the matched field is the hook's own reason, which names only a command word or path.
Set ACTION_GUARD_PUSH_HOSTS_FILE to the real push-hosts file, or every git push counts as a deny.
"""

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path
import time

HOOK = Path(__file__).resolve().parents[1] / "hooks/guardrails/action-guard.py"


def load_guard():
    spec = importlib.util.spec_from_file_location("action_guard", HOOK)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    return guard


def tool_calls(projects, cutoff):
    for path in sorted(projects.rglob("*.jsonl")):
        try:
            if path.stat().st_mtime < cutoff:
                continue
            lines = path.open(encoding="utf-8", errors="replace")
        except OSError:
            continue
        with lines:
            for line in lines:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict) or record.get("type") != "assistant":
                    continue
                content = (record.get("message") or {}).get("content")
                for item in content if isinstance(content, list) else []:
                    if isinstance(item, dict) and item.get("type") == "tool_use":
                        yield {"tool_name": item.get("name"), "tool_input": item.get("input"),
                               "cwd": record.get("cwd")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--projects-root", type=Path, default=Path("~/.claude/projects"))
    parser.add_argument("--top", type=int, default=40)
    args = parser.parse_args(argv)

    guard = load_guard()
    try:
        roots = guard.load_roots(guard.ROOTS_FILE)
    except (OSError, UnicodeError):
        roots = None
    cutoff = time.time() - args.days * 86400
    total, by_rule, rows = 0, Counter(), Counter()
    for payload in tool_calls(args.projects_root.expanduser(), cutoff):
        total += 1
        try:
            deny, rule, reason = guard.decide(payload, roots)
        except Exception as exc:  # noqa: BLE001 - the live hook denies here too
            deny, rule, reason = True, "crash", type(exc).__name__
        if not deny:
            continue
        cwd = payload["cwd"]
        lab = isinstance(cwd, str) and roots is not None and guard.inside(guard.resolve("/", cwd), roots)
        by_rule[rule] += 1
        rows[(rule, str(payload["tool_name"]), reason.split("matched: ")[-1][:80],
              "lab" if lab else "other")] += 1
    print(f"calls {total}  denies {sum(by_rule.values())}  by rule {dict(by_rule)}")
    for key, count in rows.most_common(args.top):
        print(count, *key, sep="\t")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
