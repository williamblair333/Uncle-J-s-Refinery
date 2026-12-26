#!/usr/bin/env python3
"""Say which hooks are switched off on this machine (docs/discipline-hooks.md, "Switch one off"). Read-only.

Prints one line per finding: `OFF <what> (<where>)` for a hook that won't act, `STRAY <name>` for a switch file
that names no guard, so the guard its owner meant is still on, and `UNREAD <file>` for settings it couldn't read.
Prints nothing when every hook is on. Exit 0 either way.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hooks_fail_closed import GUARDS  # noqa: E402

# Kept equal to the table in the docs by tests/test_hook_switch_report.py.
SETTINGS = {
    "answer-first": "ANSWER_FIRST",
    "ask-gate": "ASK_GATE",
    "chance-check": "CHANCE_CHECK",
    "handoff-watch-check": "HANDOFF_WATCH_CHECK",
    "self-check": "SELF_CHECK",
    "sudo-handoff-check": "SUDO_HANDOFF_CHECK",
    "tool-pick-gate": "TOOL_PICK_GATE",
    "ui-steps-scan": "UI_STEPS_SCAN",
    "workaround-scan": "WORKAROUND_SCAN",
}
ANY_CASE = {"answer-first"}  # the others take only a lower-case "off", so SELF_CHECK=OFF leaves that hook on


def guard_files(home):
    """Findings from the folder of switch files. The hooks test for a file, so a folder or a dead link is no switch."""
    folder = home / ".config" / "uj-guards" / "disabled"
    try:
        names = sorted(p.name for p in folder.iterdir() if p.is_file())
    except FileNotFoundError:
        return []
    except OSError:
        return [f"UNREAD {folder}"]
    return [f"OFF {n} (switch file)" if n in GUARDS else f"STRAY {n}" for n in names]


def settings_files(home, root):
    """Findings from the settings files Claude Code reads for this project, and from this process's environment."""
    found, seen = [], set()
    sources = []
    for path in (home / ".claude/settings.json", root / ".claude/settings.json", root / ".claude/settings.local.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict):
            found.append(f"UNREAD {path}")
            continue
        if data.get("disableAllHooks") is True:
            found.append(f"OFF every hook (disableAllHooks in {path})")
        env = data.get("env")
        sources.append((env if isinstance(env, dict) else {}, f"env in {path}"))
    sources.append((os.environ, "this session's environment"))
    for env, where in sources:
        for hook, name in SETTINGS.items():
            value = str(env.get(name, ""))
            if (value.lower() if hook in ANY_CASE else value) == "off" and hook not in seen:
                seen.add(hook)
                found.append(f"OFF {hook} ({name}=off, {where})")
    return found


def main():
    home, root = Path.home(), Path(__file__).resolve().parents[1]
    for line in guard_files(home) + settings_files(home, root):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
