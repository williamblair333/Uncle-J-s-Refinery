#!/usr/bin/env python3
"""Antigravity (agy) PreToolUse direct-file-tool guard for rules for_agy() drops.

features/antigravity/apply_permissions.py's for_agy() strips glob and relative file
deny rules from settings.json because agy's command sandbox cannot load them. In
headless ask_agy jobs, agy-jail masks those paths; in interactive agy sessions, this
hook closes the direct-file-tool gap by reading the exact dropped rules from the
explicitly configured permissions.json.

Scope: supplemental guard on direct file tools (read_file, write_file, edit_file) plus
best-effort shell token checks on run_command. Real shell isolation and non-file MCP
access controls still require an OS sandbox (bwrap / agy-jail) and server-side guards.

Installed by install_hooks.py as a copy (with permissions.json beside it) under
~/.gemini/config/refinery-file-guard/, because ask_agy jails see ~/.gemini but not this repo.

Protocol (Antigravity PreToolUse hook, camelCase JSON on stdin -> stdout):
  stdin:  {"hookEventName": "PreToolUse", "cwd": "...", "toolCall": {"name": "...", "args": {...}}}
  stdout: {"decision": "allow"} | {"decision": "deny", "reason": "..."}
          ("allow" delegates to the next hook or default policy; it does not auto-approve.)

Fail-closed: unreadable permissions.json, empty dropped rule set, missing cwd for a
relative path, or malformed input always returns {"decision": "deny", ...}. Stdlib only.
"""
import argparse
import fnmatch
import json
import os
import re
import shlex
import sys
from pathlib import Path, PurePosixPath

DEFAULT_PERMISSIONS = Path(__file__).resolve().parent / "permissions.json"
GLOB_CHARS = "*?["
FILE_TOOLS = {"read_file", "write_file", "edit_file"}
WRITE_TOOLS = {"write_file", "edit_file"}
SHELL_WRITE_HINTS = re.compile(
    r"(?:^|\s)(?:>|>>|1>|2>|&>|\btee\b|\bcp\b|\bmv\b|\brm\b|\btruncate\b|\bsed\s+-i\b|\bchmod\b|\bchown\b|\bln\b)"
)


def _sandbox_loadable(rule: str) -> bool:
    """Mirror apply_permissions.py:_sandbox_loadable exactly."""
    name, _, rest = rule.partition("(")
    if name in ("command", "mcp"):
        return True
    if not rest.endswith(")"):
        return False
    path = rest[:-1]
    return path.startswith("/") and not any(c in path for c in GLOB_CHARS)


def load_dropped_rules(permissions_path: Path) -> list[tuple[str, str]]:
    """Return (rule_kind, pattern) for every file deny rule that for_agy() drops."""
    data = json.loads(Path(permissions_path).read_text(encoding="utf-8"))
    deny = data.get("deny")
    if not isinstance(deny, list):
        raise ValueError("permissions.json missing 'deny' list")
    out: list[tuple[str, str]] = []
    for rule in deny:
        if not isinstance(rule, str) or _sandbox_loadable(rule):
            continue
        kind, sep, rest = rule.partition("(")
        if not sep or not rest.endswith(")"):
            continue
        if kind in ("read_file", "write_file"):
            pat = rest[:-1]
            if pat:
                out.append((kind, pat))
    if not out:
        raise ValueError("no dropped file deny rules found in permissions.json")
    return out


def _protected_self_paths(permissions_path: Path) -> set[str]:
    """Files the governed session may never edit/overwrite via file tools."""
    home = Path.home()
    paths = [
        Path(__file__).resolve(),
        Path(permissions_path).resolve(),
        home / ".gemini" / "config" / "hooks.json",
        home / ".gemini" / "antigravity-cli" / "settings.json",
    ]
    out: set[str] = set()
    for p in paths:
        out.add(os.path.normpath(str(p)))
        out.add(os.path.realpath(str(p)))
    return out


def _candidate_paths(raw: str, cwd: str, *, require_cwd_for_relative: bool) -> list[str]:
    """Return both lexical normpath and POSIX-ordered realpath (symlink resolved BEFORE '..')."""
    expanded = os.path.expanduser(raw)
    if not os.path.isabs(expanded):
        if not cwd:
            if require_cwd_for_relative:
                raise ValueError(f"relative path {raw!r} with unknown cwd")
            joined = expanded
        else:
            joined = os.path.join(cwd, expanded)
    else:
        joined = expanded

    # Evaluate lexical normpath AND OS-order realpath independently: on POSIX,
    # "symlink_dir/../.env" resolves symlink_dir BEFORE applying "..".
    lexical = os.path.normpath(joined)
    real = os.path.realpath(joined)
    out = [lexical]
    if real not in out:
        out.append(real)
    return out


def _matches_pattern(path_str: str, pattern: str) -> bool:
    """Match a normalized POSIX path against a glob or relative deny pattern (case-insensitive)."""
    posix = path_str.replace("\\", "/")
    parts = [p for p in PurePosixPath(posix).parts if p not in ("", "/")]
    if not parts:
        return False
    pat = pattern.replace("\\", "/")

    # Directory prefix rule such as ".git/" (relative dir, no glob): match any path component.
    if pat.endswith("/") and not any(c in pat for c in GLOB_CHARS):
        dir_parts = [p.lower() for p in pat.strip("/").split("/") if p]
        lower_parts = [p.lower() for p in parts]
        n = len(dir_parts)
        return any(lower_parts[i : i + n] == dir_parts for i in range(len(lower_parts) - n + 1))

    # Any-depth glob such as "**/.env", "**/*secret*", "**/id_rsa*".
    if pat.startswith("**/"):
        sub = pat[3:].lower()
        if "/" not in sub:
            return fnmatch.fnmatchcase(parts[-1].lower(), sub)
        return any(
            fnmatch.fnmatchcase("/".join(parts[i:]).lower(), sub)
            for i in range(len(parts))
        )

    # Relative path/glob without leading "**/": match against any trailing suffix.
    lower_pat = pat.lower()
    return any(
        fnmatch.fnmatchcase("/".join(parts[i:]).lower(), lower_pat)
        for i in range(len(parts))
    )


def _check_path(
    tool_name: str,
    raw_path: str,
    cwd: str,
    rules: list[tuple[str, str]],
    protected: set[str],
) -> str | None:
    """Return a denial reason if raw_path violates a dropped deny rule or self-protection."""
    try:
        candidates = _candidate_paths(raw_path, cwd, require_cwd_for_relative=True)
    except ValueError as exc:
        return f"Fail-closed: {exc}"

    if tool_name in WRITE_TOOLS:
        for cand in candidates:
            if cand in protected:
                return f"Blocked write to protected guard/policy file: {raw_path}"

    for kind, pat in rules:
        if kind == "write_file" and tool_name not in WRITE_TOOLS:
            continue
        # read_file deny patterns also block edit_file/write_file so restricted files cannot be probed or clobbered.
        for cand in candidates:
            if _matches_pattern(cand, pat):
                return f"Blocked by permissions.json deny rule {kind}({pat}): {raw_path}"
    return None


def _strip_redirection(token: str) -> tuple[str, bool]:
    """Strip leading shell redirection operators and report whether it was an output redirect."""
    m = re.match(r"^(?:\d*>>?|\d*&>|<>)(.+)$", token)
    if m:
        return m.group(1), True
    m = re.match(r"^<(.+)$", token)
    if m:
        return m.group(1), False
    return token, False


def _shell_tokens(cmd: str) -> list[str]:
    try:
        return shlex.split(cmd)
    except ValueError:
        return cmd.split()


def _check_command(
    cmd: str,
    cwd: str,
    rules: list[tuple[str, str]],
    protected: set[str],
) -> str | None:
    """Best-effort shell token check against dropped rules and protected guard/policy paths."""
    tokens = _shell_tokens(cmd)
    write_intent = bool(SHELL_WRITE_HINTS.search(cmd))
    read_rules = [(k, p) for k, p in rules if k == "read_file"]
    write_rules = [(k, p) for k, p in rules if k == "write_file"]

    expect_redir_target = False
    for idx, raw_tok in enumerate(tokens):
        if raw_tok in (">", ">>", "1>", "1>>", "2>", "2>>", "&>", "<"):
            expect_redir_target = raw_tok != "<"
            continue
        tok, is_out_redir = _strip_redirection(raw_tok)
        tok_write = write_intent or is_out_redir or expect_redir_target
        expect_redir_target = False

        if not tok or tok.startswith("-"):
            continue
        if idx == 0 and "/" not in tok:
            continue

        candidates = _candidate_paths(tok, cwd, require_cwd_for_relative=False)
        exists = any(os.path.lexists(c) for c in candidates)
        looks_like_path = (
            "/" in tok
            or tok.startswith(".")
            or tok.lower().endswith(".env")
            or tok.lower().startswith(("id_rsa", "id_ed25519"))
            or exists
        )

        if looks_like_path:
            for kind, pat in read_rules:
                for cand in candidates:
                    if _matches_pattern(cand, pat):
                        return f"Blocked shell reference matching {kind}({pat}): {tok}"

        if tok_write:
            for cand in candidates:
                if cand in protected:
                    return f"Blocked shell write to protected guard/policy file: {tok}"
            for kind, pat in write_rules:
                for cand in candidates:
                    if _matches_pattern(cand, pat):
                        return f"Blocked shell write matching {kind}({pat}): {tok}"
    return None


def evaluate(payload: dict, permissions_path: Path) -> dict:
    """Evaluate a PreToolUse hook payload and return the Antigravity decision object."""
    try:
        rules = load_dropped_rules(permissions_path)
        protected = _protected_self_paths(permissions_path)
    except Exception as exc:
        return {"decision": "deny", "reason": f"Fail-closed: cannot load deny rules ({exc})"}

    if not isinstance(payload, dict):
        return {"decision": "deny", "reason": "Fail-closed: hook payload must be a JSON object"}

    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return {"decision": "deny", "reason": "Fail-closed: missing toolCall in hook payload"}

    tool_name = tool_call.get("name")
    args = tool_call.get("args")
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else ""

    if not isinstance(tool_name, str) or not isinstance(args, dict):
        return {"decision": "deny", "reason": "Fail-closed: malformed toolCall name or args"}

    if tool_name in FILE_TOOLS:
        raw_path = args.get("Path") if "Path" in args else args.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            return {"decision": "deny", "reason": f"Fail-closed: {tool_name} missing Path argument"}
        reason = _check_path(tool_name, raw_path, cwd, rules, protected)
        if reason:
            return {"decision": "deny", "reason": reason}
        return {"decision": "allow"}

    if tool_name == "run_command":
        cmd = args.get("CommandLine") if "CommandLine" in args else args.get("commandLine")
        if not isinstance(cmd, str):
            return {"decision": "deny", "reason": "Fail-closed: run_command missing CommandLine"}
        reason = _check_command(cmd, cwd, rules, protected)
        if reason:
            return {"decision": "deny", "reason": reason}
        return {"decision": "allow"}

    return {"decision": "allow"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Antigravity PreToolUse direct-file-tool guard")
    ap.add_argument("--permissions", type=Path, default=DEFAULT_PERMISSIONS)
    args = ap.parse_args(argv)
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else None
    except Exception as exc:
        out = {"decision": "deny", "reason": f"Fail-closed: invalid stdin JSON ({exc})"}
    else:
        out = evaluate(payload, args.permissions)
    sys.stdout.write(json.dumps(out) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
