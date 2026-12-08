#!/usr/bin/env python3
"""Apply the Refinery file policy to Codex PreToolUse payloads."""

import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
import agy_file_guard as policy

PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Delete File|Update File|Move to): (.+)$", re.MULTILINE)


def evaluate(payload):
    name = payload["tool_name"]
    if name not in ("Bash", "apply_patch"):
        return None
    # Common input fields and PreToolUse: https://learn.chatgpt.com/docs/hooks
    # session_id is the current Codex session ID (parent ID for subagent hooks).
    cwd = payload["cwd"]
    session = payload["session_id"]
    command = payload["tool_input"]["command"]
    if not all(isinstance(value, str) for value in (cwd, session, command)):
        raise ValueError("cwd, session_id and tool_input.command must be strings")

    permissions = policy.DEFAULT_PERMISSIONS
    rules = policy.load_dropped_rules(permissions)
    surfaces = policy.load_surfaces(permissions)
    protected = policy._protected_self_paths(permissions)
    guard = Path(__file__).resolve()
    home = guard.parent.parent
    for path in (guard, home / "hooks.json", home / "config.toml", home / "AGENTS.md"):
        protected.update((str(path), os.path.realpath(path)))

    if name == "Bash":
        return policy._check_command(
            command, cwd, rules, protected, surfaces, session, interactive_only=True,
        )

    paths = PATCH_PATH.findall(command.replace("\r\n", "\n"))
    if not paths:
        return "Fail-closed: apply_patch contains no file paths"
    for path in paths:
        reason = policy._check_path(
            "edit_file", path.strip(), cwd, rules, protected, surfaces, session,
            interactive_only=True,
        )
        if reason:
            return reason
    return None


def main():
    try:
        reason = evaluate(json.load(sys.stdin))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        reason = f"Fail-closed: invalid Codex hook input or policy ({exc})"
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
