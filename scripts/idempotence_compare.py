#!/usr/bin/env python3
"""Capture Claude files and compare two installer snapshots."""
import argparse
from collections import Counter
from difflib import unified_diff
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import sys


# hooks_fail_closed.py appends an audit record on every --apply, including no-ops.
APPEND_ONLY = {"settings.json.fail-closed-history.jsonl"}


VOLATILE_DIRS = {
    "logs",         # Diagnostic logs accumulate across invocations.
    "cache",        # Downloaded and derived cache data.
    ".cache",       # Hidden cache directory used by tooling.
    "sessions",     # Claude session metadata.
    "projects",     # Claude project session transcripts.
    "debug",        # Claude per-invocation debug logs.
}


# A real install leaves hundreds of files (skills, hooks) and dozens of hook commands. Below these floors the
# installers didn't really run, and "no differences" would be meaningless.
MIN_FILES = int(os.environ.get("IDEMPOTENCE_MIN_FILES", "50"))   # tests lower these for tiny fixtures
MIN_HOOKS = int(os.environ.get("IDEMPOTENCE_MIN_HOOKS", "10"))


def excluded_file(path):
    return (
        path.name.endswith((".log", ".lock"))  # Diagnostics and runtime locks.
        or path.as_posix() in {
            "history.jsonl",                  # Claude prompt history.
            "settings.json.bak",              # Feature installers and doctor's previous settings.
            "settings.json.bak.jcm-path",      # Hook-path patcher's pre-patch settings.
            "CLAUDE.md.bak",                   # Doctor's previous routing policy.
            "keybindings.json.bak",            # Keybindings merge rollback copy.
        }
        or (path.parent == Path(".") and path.name.startswith("CLAUDE.md.bak."))
        # install.sh names its routing-policy backup with the current timestamp.
    )


def json_text(data):
    return json.dumps(data, sort_keys=True, indent=2) + "\n"


def capture(claude, snapshot):
    files = {}
    # Record link targets as well so linked skills, agents and hooks are covered.
    for directory, dirs, names in os.walk(claude, onerror=raise_walk_error):
        parent = Path(directory)
        # Bytecode can appear beside Python hooks at any depth.
        dirs[:] = [name for name in dirs if name != "__pycache__"
                   and (parent != claude or name not in VOLATILE_DIRS)]
        for name in names + dirs:
            path = parent / name
            relative = path.relative_to(claude)
            if excluded_file(relative):
                continue
            if path.is_symlink():
                files[relative.as_posix()] = f"symlink: {os.readlink(path)}"
            elif path.is_file():
                if relative.as_posix() in APPEND_ONLY:
                    data = path.read_bytes()
                    (snapshot / relative).write_bytes(data)
                    files[relative.as_posix()] = sha256(data).hexdigest()
                    continue
                with path.open("rb") as stream:
                    files[relative.as_posix()] = file_digest(stream, "sha256").hexdigest()

    (snapshot / "claude-files.json").write_text(json_text(files), encoding="utf-8")
    settings = claude / "settings.json"
    if not settings.is_file():
        return
    raw = settings.read_bytes()
    (snapshot / "settings.raw.json").write_bytes(raw)
    try:
        data = json.loads(raw)
        canonical = json_text(data)
        counts = {event: len(entries) for event, entries in data.get("hooks", {}).items()}
    except (ValueError, AttributeError, TypeError) as error:
        # Preserve the failed snapshot and let the gate complete both runs.
        (snapshot / "settings-error.txt").write_text(str(error), encoding="utf-8")
        return
    (snapshot / "settings.json").write_text(canonical, encoding="utf-8")
    (snapshot / "settings.sha256").write_text(
        sha256(canonical.encode("utf-8")).hexdigest() + "\n", encoding="utf-8"
    )
    (snapshot / "hook-counts.json").write_text(json_text(counts), encoding="utf-8")


def capture_other(snapshot, paths):
    """Hash every file under these paths. A path that isn't there is an error: its installer didn't do its work."""
    files = {}
    for top in paths:
        if not top.exists():
            raise FileNotFoundError(f"{top}: no installer wrote it")
        for path in [top] if top.is_file() else sorted(top.rglob("*")):
            if path.is_symlink():
                files[str(path)] = f"symlink: {os.readlink(path)}"
            elif path.is_file() and "__pycache__" not in path.parts and not excluded_file(path):
                files[str(path)] = sha256(path.read_bytes()).hexdigest()
    (snapshot / "other-files.json").write_text(json_text(files), encoding="utf-8")


def raise_walk_error(error):
    # A failed installer may leave no ~/.claude directory.
    if not isinstance(error, FileNotFoundError):
        raise error


def report(message):
    print(f"DIFF: {message}")
    return 1


def section_diff(name, before, after):
    return diff_text(name, before.read_text(encoding="utf-8"), after.read_text(encoding="utf-8"))


def diff_text(name, before, after):
    if before == after:
        return 0
    count = report(f"{name} changed")
    for line in unified_diff(
        before.splitlines(), after.splitlines(),
        fromfile=f"run 1/{name}", tofile=f"run 2/{name}",
        lineterm="",
    ):
        print(line)
    return count


def optional_text(path):
    return path.read_text(encoding="utf-8") if path.exists() else ""


def compare(before, after):
    count = 0
    status = before / "git-status.txt"
    dirty = status.read_text(encoding="utf-8")
    if dirty:
        count += report("run 1 git status is dirty")
        print(dirty, end="")
    count += section_diff("git status", status, after / status.name)

    old = json.loads((before / "claude-files.json").read_text(encoding="utf-8"))
    new = json.loads((after / "claude-files.json").read_text(encoding="utf-8"))
    for path in sorted(old.keys() | new.keys()):
        if old.get(path) == new.get(path):
            continue
        if path in APPEND_ONLY and (before / path).is_file() and (after / path).is_file():
            if (after / path).read_bytes().startswith((before / path).read_bytes()):
                continue
        if path == "settings.json" and old.get(path) and new.get(path):
            continue  # Report settings content below with a unified diff.
        action = "added" if path not in old else "removed" if path not in new else "changed"
        count += report(f"~/.claude/{path} {action}")

    old_other, new_other = (json.loads(optional_text(run / "other-files.json") or "{}") for run in (before, after))
    for path in sorted(old_other.keys() | new_other.keys()):
        if old_other.get(path) != new_other.get(path):
            action = "added" if path not in old_other else "removed" if path not in new_other else "changed"
            count += report(f"{path} {action}")

    old_settings = optional_text(before / "settings.json")
    new_settings = optional_text(after / "settings.json")
    for run, snapshot, settings in ((1, before, old_settings), (2, after, new_settings)):
        if not settings:
            error = optional_text(snapshot / "settings-error.txt")
            detail = f"is invalid ({error})" if error else "is missing"
            count += report(f"run {run} settings.json {detail}")
    if old_settings != new_settings:
        count += diff_text("settings.json", old_settings, new_settings)
    elif new_settings and old.get("settings.json") != new.get("settings.json"):
        count += diff_text("settings.json (raw)", optional_text(before / "settings.raw.json"),
                           optional_text(after / "settings.raw.json"))

    new_hooks = json.loads(new_settings or "{}").get("hooks", {})
    count += diff_text("hook counts", optional_text(before / "hook-counts.json"),
                       optional_text(after / "hook-counts.json"))

    command_events = {}
    for event, entries in new_hooks.items():
        for entry in entries:
            for hook in entry["hooks"]:
                if command := hook.get("command"):
                    command_events.setdefault(command, []).append(event)
    for command, events in sorted(command_events.items()):
        if len(events) > 1:
            count += report(f"duplicate hook command ({', '.join(events)}): {command!r}")

    cron = after / "crontab.txt"
    count += section_diff("crontab", before / cron.name, cron)
    lines = Counter(line for line in cron.read_text(encoding="utf-8").splitlines() if line.strip())
    for line, occurrences in sorted(lines.items()):
        if occurrences > 1:
            count += report(f"duplicate crontab line ({occurrences} copies): {line!r}")

    # Say what was compared, so a pass can't be an empty comparison in disguise.
    hook_total = sum(len(entry["hooks"]) for entries in new_hooks.values() for entry in entries)
    print(f"COVERAGE: {len(new)} files under ~/.claude, {len(new_other)} other files, {hook_total} hook commands in "
          f"{len(new_hooks)} events, {sum(lines.values())} crontab lines, "
          f"{len(dirty.splitlines())} git status entries")
    if len(new) < MIN_FILES or hook_total < MIN_HOOKS:
        count += report(f"snapshot too small to prove anything ({len(new)} files, {hook_total} hooks; "
                        f"need >= {MIN_FILES} and >= {MIN_HOOKS})")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path, nargs="+")
    parser.add_argument("--capture", action="store_true",
                        help="capture Claude files from FIRST into snapshot SECOND")
    parser.add_argument("--capture-other", action="store_true",
                        help="capture the files and folders SECOND... into snapshot FIRST")
    args = parser.parse_args()
    if len(args.second) > 1 and not args.capture_other:
        parser.error("only --capture-other takes more than two paths")
    try:
        if args.capture_other:
            capture_other(args.first, args.second)
            return 0
        if args.capture:
            capture(args.first, args.second[0])
            return 0
        return 1 if compare(args.first, args.second[0]) else 0
    except (OSError, ValueError, AttributeError, KeyError, TypeError) as error:
        print(f"Snapshot error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
