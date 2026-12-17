#!/usr/bin/env python3
"""Apply the Refinery file policy to Codex PreToolUse payloads."""

import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
import agy_file_guard as policy

PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Delete File|Update File|Move to): (.+)$", re.MULTILINE)
SHELL_SEPARATORS = {";", "&&", "||", "|", "|&", "&"}
OPAQUE_WRITERS = {"apply_patch", "patch", "awk", "gawk", "mawk"}
INLINE_INTERPRETERS = {"bash", "sh", "dash", "zsh", "ksh", "python", "python3", "perl", "node", "ruby"}
SHELL_WRAPPERS = {"builtin", "command", "env", "exec", "nohup", "nice", "timeout", "stdbuf"}
READ_COMMANDS = {"cat", "head", "tail", "ls", "stat", "wc", "grep", "rg", "diff",
                 "file", "tree", "find", "sed"}
READ_GIT_COMMANDS = {"diff", "log", "show", "status", "blame", "ls-files"}
REDIRECTS = {">", ">>", "<", "&>", "<>"}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z_0-9]*=")
PYTHON = re.compile(r"python(?:\d+(?:\.\d+)*)?")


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
    if any((token in REDIRECTS and token != "<") or ASSIGNMENT.match(token) for token in tokens):
        return False
    executable, *args = unwrapped
    name = Path(executable).name
    if executable not in {name, f"/usr/bin/{name}", f"/bin/{name}"}:
        return False
    options = {arg.partition("=")[0] for arg in args if arg.startswith("-")}
    if name == "git":
        return bool(args and args[0] in READ_GIT_COMMANDS and not options & {
            "--output", "-o", "--ext-diff", "--textconv", "--open-files-in-pager",
        })
    if name == "sed":
        return len(args) >= 2 and args[0] == "-n" and bool(
            re.fullmatch(r"(?:[0-9]+(?:,[0-9]+|,\$)?|\$)?p", args[1])
        ) and all(not arg.startswith("-") for arg in args[2:])
    if name == "find":
        return not options & {"-exec", "-execdir", "-ok", "-okdir", "-delete",
                              "-fprint", "-fprint0", "-fprintf", "-fls", "-files0-from"}
    if name == "rg":
        return not options & {"--pre", "--pre-glob", "--hostname-bin"}
    if name == "tree":
        return not any(option.startswith("-o") or option == "--output" for option in options)
    return name in READ_COMMANDS


def _script_index(tokens, unwrapped):
    """Locate a direct Python script operand without blessing its arguments."""
    if (tokens != unwrapped or not PYTHON.fullmatch(Path(unwrapped[0]).name)
            or any(token in REDIRECTS for token in tokens)):
        return None
    first_arg = 2 if unwrapped[1:2] == ["-B"] else 1
    if len(unwrapped) > first_arg and unwrapped[first_arg].endswith(".py"):
        return first_arg
    return None


def _guarded_paths(tokens, cwd, rules, protected, surfaces, script_index):
    write_patterns = [pattern for kind, pattern in rules if kind == "write_file"]
    surface_found = False
    for idx, token in enumerate(tokens):
        value = token
        if "=" in token and (token.startswith("-") or ASSIGNMENT.match(token)):
            value = token.partition("=")[2]
        if not value or value in REDIRECTS:
            continue
        for path in policy._candidate_paths(value, cwd, require_cwd_for_relative=False):
            if (path in protected or policy._is_token_path(path)
                    or any(policy._matches_pattern(path, pattern) for pattern in write_patterns)):
                return True, surface_found
            if idx != script_index and policy.is_surface(path, surfaces):
                surface_found = True
    return False, surface_found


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
        if not unwrapped:
            return "Blocked shell command with an unrecognized wrapper or assignment"
        executable = Path(unwrapped[0]).name
        args = unwrapped[1:]
        interpreter = executable in INLINE_INTERPRETERS or PYTHON.fullmatch(executable)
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
            read_only_allowlist=False,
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
        if executable == "sed" and not _is_read_only(tokens, unwrapped):
            plain_substitution = (
                in_place and len(args) >= 3
                and (args[0] == "--in-place" or re.fullmatch(r"-[En]*i", args[0]))
                and re.fullmatch(r"s/[^/\\\n]+/[^/\\\n]*/[gIp0-9]*", args[1])
                and all(not arg.startswith("-") for arg in args[2:])
            )
            if not plain_substitution:
                return "Blocked shell command whose file operations cannot be inspected"
    if not all(_is_read_only(tokens, unwrapped) for tokens, unwrapped in commands):
        guarded_paths = [
            _guarded_paths(tokens, cwd, rules, protected, surfaces, _script_index(tokens, unwrapped))
            for tokens, unwrapped in commands
        ]
        if any(protected_found for protected_found, _ in guarded_paths):
            return "Blocked Bash access to a protected path outside the read-only allowlist"
        if any(surface_found for _, surface_found in guarded_paths):
            if not policy._has_interactive_clearance(session, time.time()):
                return "Blocked Bash access to a guarded path outside the read-only allowlist without clearance"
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
    # apply_patch also accepts the caller's clearance (12-16, BACKLOG 2b): ask_codex(edits=True)
    # writes it per job and the jail ro-binds it at /run, where neither jailed nor host Codex can
    # write. Claude grants it by asking for edits, as with ask_agy. Shell writes stay interactive-only.
    for path in paths:
        reason = policy._check_path(
            "edit_file", path.strip(), cwd, rules, protected, surfaces, session,
            interactive_only=True,
        )
        if reason and reason.startswith(SURFACE_DENIAL) and _caller_cleared(path.strip(), cwd):
            continue
        if reason:
            return reason
    return None


SURFACE_DENIAL = "Blocked write to surface "


def _caller_cleared(path, cwd):
    """True when the job's caller clearance covers every form of path (its root is the scope)."""
    try:
        candidates = policy._candidate_paths(path, cwd, require_cwd_for_relative=True)
    except ValueError:
        return False
    now = time.time()
    return bool(candidates) and all(policy._headless_clearance_miss(c, now) is None for c in candidates)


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
