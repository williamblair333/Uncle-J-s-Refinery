#!/usr/bin/env python3
"""Find deny and ask rules Claude Code can't use, in the settings files it reads for this project. Read-only.

A rule is `Tool` or `Tool(specifier)`. In any other shape it's kept in the file and protects nothing: from
an unknown date until 2026-06-06 all 36 deny rules read `Edit ~/.bashrc`, and every one was ignored. Claude
Code warns about that when a session opens on a screen, which an unattended session doesn't have.

Prints `RULES <how many it read>`, then `BAD <list> <rule> (<file>)` for each unusable rule and `UNREAD <file>`
for settings it couldn't read. A tool name it doesn't know isn't reported: the list of tools changes too often. Two rules run
together, `Bash(a) && Edit(b)`, pass as one, because a specifier may hold brackets.
"""
import json
import re
from pathlib import Path

RULE = re.compile(r"(?:[A-Z]\w*|\w*[_*][\w*-]*)(?:\(.*\))?", re.S)


def check(home, root):
    count, found = 0, []
    for path in (home / ".claude/settings.json", root / ".claude/settings.json", root / ".claude/settings.local.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            data = None
        rules = data.get("permissions", {}) if isinstance(data, dict) else None
        lists = [rules.get(kind, []) for kind in ("deny", "ask")] if isinstance(rules, dict) else [None]
        if not all(isinstance(x, list) for x in lists):
            found.append(f"UNREAD {path}")
            continue
        for kind, rows in zip(("deny", "ask"), lists):
            count += len(rows)
            found += [f"BAD {kind} {json.dumps(r)} ({path})" for r in rows
                      if not (isinstance(r, str) and RULE.fullmatch(r.strip()))]
    return [f"RULES {count}", *found]


if __name__ == "__main__":
    print("\n".join(check(Path.home(), Path(__file__).resolve().parents[1])))
