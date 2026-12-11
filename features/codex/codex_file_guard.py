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
SHELL_WRAPPERS = {"builtin", "command", "env", "exec", "nohup", "nice", "timeout", "stdbuf"}
READ_COMMANDS = {"cat", "head", "tail", "ls", "stat", "wc", "grep", "rg", "diff"}
READ_GIT_COMMANDS = {"diff", "log", "show", "status"}
REDIRECTS = {">", ">>", "<", "&>", "<>"}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z_0-9]*=")


def _unwrap(tokens):
    args = list(tokens)
    while args:
        if ASSIGNMENT.match(args[0]):
            args.pop(0)
            continue
        wrapper = Path(args[0]).name
        if wrapper not in SHELL_WRAPPERS:
            return args
        args.pop(0)
        if wrapper == "stdbuf":
            while args and re.fullmatch(r"-[ioe][0-9LKMG]+", args[0]):
                args.pop(0)
        if args and args[0] == "--":
            args.pop(0)
        if wrapper == "timeout":
            if not args or not re.fullmatch(r"[0-9.]+[smhd]?", args.pop(0)):
                return []
        if args and args[0].startswith("-"):
            return []
    return []


def _is_read_only(tokens, unwrapped):
    if not unwrapped or any(token in REDIRECTS or ASSIGNMENT.match(token) for token in tokens):
        return False
    executable, *args = unwrapped
    name = Path(executable).name
    if executable not in {name, f"/usr/bin/{name}", f"/bin/{name}"}:
        return False
    if name == "git":
        return bool(args and args[0] in READ_GIT_COMMANDS and all(
            not arg.startswith("-") or arg in {"--", "--short", "--stat", "--oneline",
                                               "--no-ext-diff", "--no-textconv"}
            for arg in args[1:]
        ))
    return name in READ_COMMANDS and all(
        not arg.startswith("-") or arg in {"--", "-n", "-l", "-i", "-r", "-R", "-a", "-c", "-F",
                                          "-E", "-H", "-q", "-s", "-w", "-v", "-u", "--line-number"}
        for arg in args
    )


def _mentions_guarded_path(tokens, cwd, rules, protected, surfaces):
    write_patterns = [pattern for kind, pattern in rules if kind == "write_file"]
    for token in tokens:
        value = token
        if "=" in token and (token.startswith("-") or ASSIGNMENT.match(token)):
            value = token.partition("=")[2]
        if not value or value in REDIRECTS:
            continue
        for path in policy._candidate_paths(value, cwd, require_cwd_for_relative=False):
            if (path in protected or policy._is_token_path(path) or policy.is_surface(path, surfaces)
                    or any(policy._matches_pattern(path, pattern) for pattern in write_patterns)):
                return True
    return False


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
        elif token and all(char in ";&|<>()" for char in token) and token not in REDIRECTS:
            return "Blocked shell command with unsupported operators"
        else:
            segments[-1].append(token)

    commands = [(tokens, _unwrap(tokens)) for tokens in segments if tokens]
    for tokens, unwrapped in commands:
        executable = Path(unwrapped[0]).name if unwrapped else ""
        args = unwrapped[1:]
        interpreter = executable in INLINE_INTERPRETERS or re.fullmatch(r"python\d+(?:\.\d+)+", executable)
        opaque = (
            executable in OPAQUE_WRITERS
            or executable == "git" and "apply" in args
            or interpreter and any(
                re.fullmatch(r"-[A-Za-z]*[ce][A-Za-z]*", arg)
                or arg.partition("=")[0] in {"--eval", "--print", "--command"}
                for arg in args
            )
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
    if any(_mentions_guarded_path(tokens, cwd, rules, protected, surfaces) for tokens, _ in commands):
        if not all(_is_read_only(tokens, unwrapped) for tokens, unwrapped in commands):
            return "Blocked Bash access to a guarded path outside the read-only allowlist"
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
