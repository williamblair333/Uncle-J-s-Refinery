"""Check or install the action guard under CLAUDE_HOME and seed its push hosts."""

import json
import os
import runpy
import shlex
import subprocess
import stat
import sys
import tempfile
from pathlib import Path

STACK_ROOT = Path(__file__).resolve().parents[1]
HOOK = STACK_ROOT / "hooks" / "guardrails" / "action-guard.py"
MARKER = "/guardrails/action-guard.py"


def claude_dir():
    return Path(os.environ.get("CLAUDE_HOME") or Path.home() / ".claude").absolute()


def link_path(base):
    return base / "hooks" / "guardrails" / "action-guard.py"


def command(base):
    installed = shlex.quote(str(link_path(base)))
    return ('[ -f "$HOME/.config/uj-guards/disabled/action-guard" ] && exit 0; '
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


def seed_hosts():
    hosts = Path.home() / ".config/uj-guards/action-guard-push-hosts"
    if hosts.exists():
        return
    try:
        url = subprocess.check_output(
            ["git", "-C", str(STACK_ROOT), "remote", "get-url", "origin"],
            text=True, stderr=subprocess.DEVNULL, timeout=2,
        )
        host = runpy.run_path(str(HOOK))["url_host"](url.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return  # No usable origin. Leave pushes disabled.
    if host:
        hosts.parent.mkdir(parents=True, exist_ok=True)
        try:
            with hosts.open("x", encoding="utf-8") as output:
                print(host, file=output)
        except FileExistsError:
            pass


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
    found = False
    changed = False
    for group in groups:
        hooks = group.get("hooks", [])
        kept = []
        for hook in hooks:
            current = hook.get("command")
            if isinstance(current, str) and MARKER in current:
                if (not found and group.get("matcher") == "*" and hook.get("type") == "command"
                        and current == expected):
                    found = True
                    kept.append(hook)
                    continue
                changed = True
            else:
                kept.append(hook)
        if len(kept) == len(hooks):
            updated_groups.append(group)
        elif kept:
            updated_groups.append({**group, "hooks": kept})

    if not found:
        updated_groups.append({"matcher": "*", "hooks": [
            {"type": "command", "command": expected, "timeout": 10}
        ]})
        changed = True
    if changed:
        data.setdefault("hooks", {})["PreToolUse"] = updated_groups
        write_settings(settings, data)
    seed_hosts()
    return check(base)


def write_settings(settings, data):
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


def uninstall(base):
    """Remove every action-guard PreToolUse entry and our symlink. The push-hosts file stays."""
    settings = base / "settings.json"
    try:
        data = load(settings)
    except (ValueError, AttributeError, TypeError):
        return "unreadable"
    link = link_path(base)
    if link.exists() and not link.is_symlink():
        return "blocked"
    groups = data.get("hooks", {}).get("PreToolUse", [])
    updated_groups = []
    for group in groups:
        hooks = group.get("hooks", [])
        kept = [hook for hook in hooks
                if not (isinstance(hook.get("command"), str) and MARKER in hook["command"])]
        if len(kept) == len(hooks):
            updated_groups.append(group)
        elif kept:
            updated_groups.append({**group, "hooks": kept})
    if updated_groups != groups:
        data["hooks"]["PreToolUse"] = updated_groups
        write_settings(settings, data)
    if link.is_symlink():
        link.unlink()
    return "removed" if check(base) == "missing" else check(base)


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
    actions = ("check", "install", "uninstall")
    if len(argv) != 2 or argv[1] not in actions:
        print("usage: action_guard_install.py check|install|uninstall", file=sys.stderr)
        return 2
    if os.environ.get("UJ_GUARD_INSTALL_ALLOW_WORKTREE") != "1" and linked_worktree():
        print("run this from the main checkout, not a linked worktree: "
              "the global hook must not point into a worktree that can be removed", file=sys.stderr)
        print("worktree")
        return 0 if argv[1] == "check" else 1
    base = claude_dir()
    if argv[1] == "check":
        state = check(base)
    else:
        try:
            state = install(base) if argv[1] == "install" else uninstall(base)
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    print(state)
    return 0 if state in {"installed", "removed"} or argv[1] == "check" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
