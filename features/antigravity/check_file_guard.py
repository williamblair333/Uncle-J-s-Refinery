#!/usr/bin/env python3
"""Probe the installed Antigravity file guard for refinery-doctor."""
import json
import shlex
import subprocess
import sys
from pathlib import Path

from install_hooks import DEFAULT_CONFIG, HOOK_NAME, TIMEOUT, _load_hooks, hook_entry


def check() -> None:
    hooks_path = DEFAULT_CONFIG / "hooks.json"
    entry = _load_hooks(hooks_path).get(HOOK_NAME)
    if entry is None:
        raise ValueError(f"{HOOK_NAME} missing from {hooks_path}")
    try:
        command = shlex.split(entry["PreToolUse"][0]["hooks"][0]["command"])
        guard = Path(command[1])
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid {HOOK_NAME} entry in {hooks_path}") from exc
    # Only execute the installer-style hook, with literal arguments and no shell.
    if not guard.is_absolute() or entry != hook_entry(guard.parent):
        raise ValueError(f"unexpected {HOOK_NAME} command or settings in {hooks_path}")
    for path in (guard, Path(command[3])):
        if not path.is_file():
            raise ValueError(f"missing {path}")

    sample = "/tmp/refinery-doctor/.env"
    payload = {
        "hookEventName": "PreToolUse",
        "cwd": "/tmp/refinery-doctor",
        "toolCall": {"name": "read_file", "args": {"Path": sample}},
    }
    result = subprocess.run(command, input=json.dumps(payload), text=True,
                            capture_output=True, check=True, timeout=TIMEOUT)
    decision = json.loads(result.stdout)
    if not isinstance(decision, dict) or decision.get("decision") != "deny":
        raise ValueError(f"guard did not deny read_file of {sample}")
    reason = decision.get("reason")
    if isinstance(reason, str) and reason.startswith("Fail-closed:"):
        raise ValueError(f"guard probe failed: {reason}")


def main() -> int:
    try:
        check()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
