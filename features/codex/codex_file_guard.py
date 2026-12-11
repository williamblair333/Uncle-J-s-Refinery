#!/usr/bin/env python3
"""Apply the Refinery file policy to Codex PreToolUse payloads."""

import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.dont_write_bytecode = True
import agy_file_guard as policy

PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Delete File|Update File|Move to): (.+)$", re.MULTILINE)
SHELL_SEPARATORS = {";", "&&", "||", "|", "|&", "&"}
OPAQUE_WRITERS = {"apply_patch", "patch"}
INLINE_INTERPRETERS = {"bash", "sh", "dash", "zsh", "ksh", "python", "python3", "perl", "node", "ruby"}


def _check_shell(command, cwd, rules, protected, surfaces, session):
    if any(marker in command for marker in ("\n", "`", "$(", "${")):
        return "Blocked shell command with dynamic or multiline syntax"

    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    segments = [[]]
    for token in lexer:
        if token in SHELL_SEPARATORS:
            segments.append([])
        elif token and all(char in ";&|<>()" for char in token) and token not in {
            ">", ">>", "<", "&>", "<>",
        }:
            return "Blocked shell command with unsupported operators"
        else:
            segments[-1].append(token)

    for tokens in filter(None, segments):
        executable = Path(tokens[0]).name
        args = tokens[1:]
        opaque = (
            executable in OPAQUE_WRITERS
            or executable == "git" and "apply" in args
            or executable in INLINE_INTERPRETERS
            and any(re.fullmatch(r"-[A-Za-z]*[ce][A-Za-z]*", arg) for arg in args)
        )
        if opaque or executable in {"eval", "source", "."}:
            return "Blocked shell command whose file operations cannot be inspected"
        if executable in {"cd", "pushd", "popd"} and len(segments) > 1:
            return "Blocked directory changes in a compound shell command"

        reason = policy._check_command(
            shlex.join(tokens), cwd, rules, protected, surfaces, session, interactive_only=True,
        )
        if reason:
            return reason

        in_place = executable in {"sed", "perl"} and any(
            arg.startswith("--in-place") or re.match(r"^-[A-Za-z]*i", arg) for arg in args
        )
        if in_place:
            write_rules = [(kind, pattern) for kind, pattern in rules if kind == "write_file"]
            for arg in args:
                if arg.startswith("-"):
                    continue
                reason = policy._check_write_token(
                    arg, cwd, write_rules, protected, surfaces, session, interactive_only=True,
                )
                if reason:
                    return reason
    return None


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
    rules = policy.load_dropped_rules(permissions, include_sandbox_rules=True)
    surfaces = policy.load_surfaces(permissions)
    protected = policy._protected_self_paths(permissions)
    guard = Path(__file__).resolve()
    home = guard.parent.parent
    for path in (guard, home / "hooks.json", home / "config.toml", home / "AGENTS.md"):
        protected.update((str(path), os.path.realpath(path)))
    rules.append(("write_file", str(guard.parent) + "/"))

    if name == "Bash":
        return _check_shell(command, cwd, rules, protected, surfaces, session)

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
