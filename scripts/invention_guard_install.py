"""Check or install the invention-guard PreToolUse hook in Claude's global settings.

    python3 scripts/invention_guard_install.py check    # prints installed | missing | blocked | unreadable
    python3 scripts/invention_guard_install.py install  # symlink + one PreToolUse entry

install.sh (section 5b2) and refinery-doctor (`--check invention-guard`) both call this, so the
two can't drift. CLAUDE_HOME moves the Claude folder (default ~/.claude), as in install.sh.

- installed: the symlink points at this checkout's hook and a PreToolUse hook runs it.
- missing: the symlink or the entry is absent (or the symlink points elsewhere).
- blocked: a regular file sits where the symlink goes. Install never deletes it; look first.
- unreadable: settings.json can't be read as a JSON object with valid PreToolUse lists.

Install removes stale commands and adds the exact entry if absent. Settings updates
atomically replace the resolved target and preserve its mode.
"""

import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

STACK_ROOT = Path(__file__).resolve().parents[1]
HOOK = STACK_ROOT / "hooks" / "guardrails" / "invention-guard.py"
MARKER = "/guardrails/invention-guard.py"


def claude_dir():
    return Path(os.environ.get("CLAUDE_HOME") or Path.home() / ".claude").absolute()


def link_path(base):
    return base / "hooks" / "guardrails" / "invention-guard.py"


def command(base):
    installed = shlex.quote(str(link_path(base)))
    return ('[ -f "$HOME/.config/uj-guards/disabled/invention-guard" ] && exit 0; '
            f"python3 {installed}")


def has_entry(groups, expected):
    return any(group.get("matcher") == "*" and hook.get("type") == "command"
               and hook.get("command") == expected
               for group in groups for hook in group.get("hooks", []))


def link_ok(base):
    link = link_path(base)
    return link.is_symlink() and link.exists() and link.resolve() == HOOK.resolve()


def load(settings):
    try:
        contents = settings.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    data = json.loads(contents)
    if not isinstance(data, dict):
        raise ValueError("settings.json is not a JSON object")
    groups = data.get("hooks", {}).get("PreToolUse", [])
    if not isinstance(groups, list):
        raise TypeError("PreToolUse is not a list")
    for group in groups:
        hooks = group.get("hooks", [])
        if not isinstance(hooks, list) or any(not isinstance(hook, dict) for hook in hooks):
            raise TypeError("group hooks must be a list of objects")
    return data


def check(base):
    try:
        data = load(base / "settings.json")
    except (OSError, ValueError, AttributeError, TypeError):
        return "unreadable"
    link = link_path(base)
    if link.exists() and not link.is_symlink():
        return "blocked"
    groups = data.get("hooks", {}).get("PreToolUse", [])
    return "installed" if link_ok(base) and has_entry(groups, command(base)) else "missing"


def install(base):
    settings = base / "settings.json"
    try:
        data = load(settings)
    except (ValueError, AttributeError, TypeError):
        return "unreadable"
    link = link_path(base)
    if link.exists() and not link.is_symlink():
        return "blocked"
    if not link_ok(base):
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            link.unlink()
        link.symlink_to(HOOK)
    expected = command(base)
    groups = data.get("hooks", {}).get("PreToolUse", [])
    updated_groups = []
    changed = False
    for group in groups:
        hooks = group.get("hooks", [])
        kept = []
        for hook in hooks:
            current = hook.get("command")
            if isinstance(current, str) and MARKER in current and current != expected:
                changed = True
            else:
                kept.append(hook)
        if len(kept) == len(hooks):
            updated_groups.append(group)
        elif kept:
            updated_groups.append({**group, "hooks": kept})

    if not has_entry(updated_groups, expected):
        updated_groups.append({"matcher": "*", "hooks": [
            {"type": "command", "command": expected, "timeout": 10}
        ]})
        changed = True
    if changed:
        data.setdefault("hooks", {})["PreToolUse"] = updated_groups
        target = settings.resolve() if settings.is_symlink() else settings
        mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o600
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as output:
            temporary = Path(output.name)
            try:
                os.fchmod(output.fileno(), mode)
                json.dump(data, output, indent=2)
                output.write("\n")
                output.flush()
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
    return check(base)


def linked_worktree():
    # Inspect the installer checkout even when invoked from another Git repository.
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"):
        env.pop(key, None)

    def git_path(option):
        path = subprocess.check_output(
            ["git", "-C", str(STACK_ROOT), "rev-parse", option],
            env=env, text=True, stderr=subprocess.DEVNULL,
        ).rstrip("\n")
        return (STACK_ROOT / path).resolve()

    try:
        return git_path("--absolute-git-dir") != git_path("--git-common-dir")
    except (OSError, subprocess.CalledProcessError):
        return False  # A release archive need not be a Git checkout.


def main(argv):
    if len(argv) != 2 or argv[1] not in ("check", "install"):
        print("usage: invention_guard_install.py check|install", file=sys.stderr)
        return 2
    if os.environ.get("UJ_GUARD_INSTALL_ALLOW_WORKTREE") != "1" and linked_worktree():
        print("run this from the main checkout, not a linked worktree: "
              "the global hook must not point into a worktree that can be removed", file=sys.stderr)
        print("worktree")
        return 0 if argv[1] == "check" else 1
    base = claude_dir()
    if argv[1] == "install":
        try:
            state = install(base)
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    else:
        state = check(base)
    print(state)
    return 0 if argv[1] == "check" or state == "installed" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
