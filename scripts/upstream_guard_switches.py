#!/usr/bin/env python3
"""Give the hooks from dwarvesf/claude-guardrails an off switch each (docs/discipline-hooks.md, "Switch one off").

Upstream's hooks can only be stopped by editing settings.json. This puts the same switch-file test in front of them
that hooks_fail_closed.py writes for our own guards. Upstream's installer merges by comparing whole entries, so each
install adds the plain hook again beside the switched one; this folds the two into one, with upstream's newest text.
install-guardrails.sh runs it last. Safe to re-run; a backup is written before any change.

What happens when a hook fails stays as upstream has it: the command goes through. Run --undo before upstream's
uninstall.sh, which recognises only its own entries.

Exit: 0 done or nothing to do, 1 (--check) a hook has no switch, 2 can't read or write, 3 the file changed meanwhile.
"""
import argparse
import json
import os
import stat
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hooks_fail_closed import (  # noqa: E402
    SettingsChanged, digest, prefix, replace_settings, staged_write, unique_object)

# Name -> how upstream's command starts, a text only that hook has, and how it ends. scan-commit is that path alone.
UPSTREAM = {
    "rm-root-guard": ("bash -c '", "BLOCKED: Destructive delete", "fi'"),
    "exfil-guard": ("bash -c '", "BLOCKED: Potential data exfiltration", "fi'"),
    "bypass-flag-guard": ("bash -c '", "BLOCKED: Cannot escalate permissions", "fi'"),
    "scan-commit": ("~/.claude/hooks/scan-commit/scan-commit.sh", "", ""),
}


def groups_of(data):
    """The PreToolUse groups upstream writes to: those for Bash alone."""
    groups = (data.get("hooks") or {}).get("PreToolUse") or []
    return [g for g in groups if g.get("matcher") == "Bash" and isinstance(g.get("hooks"), list)]


def identify(hook):
    """(name, has its switch) for an upstream hook, else (None, False)."""
    command = hook.get("command")
    if isinstance(command, str):
        for name, (start, text, end) in UPSTREAM.items():
            switch = prefix(name, None)
            bare = command.removeprefix(switch)
            if bare == start if not text else bare.startswith(start) and text in bare and bare.endswith(end):
                return name, bare != command
    return None, False


def found(data):
    """Name -> [has its switch, ...], one for each entry."""
    result = {name: [] for name in UPSTREAM}
    for group in groups_of(data):
        for hook in group["hooks"]:
            name, switched = identify(hook)
            if name:
                result[name].append(switched)
    return result


def without_switch(data):
    return {name for name, entries in found(data).items() if not all(entries)}


def add(data):
    """Switch every plain hook. One whose text is already there with a switch goes; no text that blocks is lost."""
    switched, plain = {}, {}
    for group in groups_of(data):
        for hook in group["hooks"]:
            name, has_switch = identify(hook)
            if name:
                (switched if has_switch else plain).setdefault(name, []).append(hook)
    drop = set()
    for name, hooks in plain.items():
        switch, old = prefix(name, None), switched.get(name, [])
        seen, new = {hook["command"].removeprefix(switch) for hook in old}, []
        for hook in hooks:
            if hook["command"] in seen:
                drop.add(id(hook))
            else:
                seen.add(hook["command"])
                new.append(hook)
        if len(old) == len(new) == len(hooks) == 1:  # upstream changed the text: update the entry, keep its other fields
            old[0]["command"] = switch + new[0]["command"]
            drop.add(id(new[0]))
        else:
            for hook in new:
                hook["command"] = switch + hook["command"]
    if drop:
        emptied = []
        for group in groups_of(data):
            kept = [hook for hook in group["hooks"] if id(hook) not in drop]
            if group["hooks"] and not kept:
                emptied.append(id(group))
            group["hooks"] = kept
        data["hooks"]["PreToolUse"] = [g for g in data["hooks"]["PreToolUse"] if id(g) not in emptied]


def undo(data):
    for group in groups_of(data):
        for hook in group["hooks"]:
            name, switched = identify(hook)
            if switched:
                hook["command"] = hook["command"].removeprefix(prefix(name, None))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--settings", type=Path, default=Path.home() / ".claude/settings.json")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--apply", action="store_true", help="add the switches")
    actions.add_argument("--check", action="store_true", help="say which hooks have one; change nothing")
    actions.add_argument("--undo", action="store_true", help="take the switches out again")
    args = parser.parse_args()
    try:
        path = args.settings.expanduser().resolve()  # a linked settings.json stays a link
        try:
            original = path.read_bytes()
        except FileNotFoundError:
            print(f"    OK  no {path}: nothing to do")
            return 0
        data = json.loads(original, object_pairs_hook=unique_object)
        before = json.dumps(data)
        if args.check:
            for name, entries in found(data).items():
                print(f"{name}: " + ("not installed" if not entries else
                                     "has its switch" if all(entries) else "NO SWITCH"))
            return 1 if without_switch(data) else 0
        (add if args.apply else undo)(data)
        if json.dumps(data) == before:
            print("    OK  nothing to change")
        else:
            stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 10**9:09d}"
            backup = path.with_name(f"{path.name}.bak.upstream-switches.{stamp}")
            mode = stat.S_IMODE(path.stat().st_mode)
            with staged_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", mode) as updated:
                with open(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "wb") as stream:
                    stream.write(original)
                try:
                    replace_settings(updated, path, digest(original))
                except BaseException:
                    backup.unlink()
                    raise
            print(f"    OK  changed {path}; it takes effect at the next session start (backup: {backup.name})")
        if args.apply:
            for name, entries in found(data).items():
                print(f"    {'OK ' if entries else '.. '} {name}: " + (
                    "has its switch" if entries else "not installed, or upstream changed its text"))
    except SettingsChanged as exc:
        print(f"upstream_guard_switches: {exc}; nothing was changed, run this again", file=sys.stderr)
        return 3
    except (OSError, ValueError, AttributeError, TypeError, KeyError, RecursionError) as exc:
        print(f"upstream_guard_switches: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
