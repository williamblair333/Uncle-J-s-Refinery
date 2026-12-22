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

Known gaps of a token guard include inline code without a recognizable file token
(node -e or perl -e 'unlink ...' with a computed name), Git commands that rewrite
the work tree without naming the file (git stash pop, git reset --hard, git apply),
and paths built at runtime. Real isolation comes from the OS sandbox (agy-jail / bwrap).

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
import stat
import sys
import time
from pathlib import Path, PurePosixPath

DEFAULT_PERMISSIONS = Path(__file__).resolve().parent / "permissions.json"
GLOB_CHARS = "*?["
FILE_TOOLS = {"read_file", "write_file", "edit_file"}
WRITE_TOOLS = {"write_file", "edit_file"}
SHELL_CODE_WRITE_HINTS = re.compile(
    r"(?:^|\s)(?:"
    r"python(?:\d+(?:\.\d+)*)?\b[^\n]*?\s-c\b"
    r"|(?:python(?:\d+(?:\.\d+)*)?|bash|sh|zsh|dash|ksh|node|perl|ruby)\b[^\n]*<<"
    r")"
    r"|<<[^\n]*\b(?:python(?:\d+(?:\.\d+)*)?|bash|sh|zsh|dash|ksh|node|perl|ruby)\b"
)
WRITE_VERBS = frozenset(
    "tee cp mv rm touch truncate chmod chown ln install dd rsync patch sponge unlink shred wget".split()
)
GIT_WRITES = frozenset(
    "checkout restore apply mv rm reset clean stash pull merge rebase am cherry-pick revert switch".split()
)
SHELLS = frozenset("bash sh zsh dash ksh fish su".split())
# Keep raw operators distinct from quoted or escaped words, even for e.g. '|'.
SHELL_LEXEME = re.compile(
    r"""(?P<word>(?:[^ \t\r\n\\'";&|<>()`]|\\.|'[^']*'|"(?:[^"\\]|\\.)*")+)"""
    r"|(?P<redirect>&>>?|>\||>>|>&|<>|>|<&|<<|<)"
    r"|(?P<separator>&&|\|\||[;&|\n()`]|\Z)|[ \t\r]+"
    r"|(?P<invalid>.)", re.DOTALL,
)
INTERACTIVE_TOKEN_PREFIX = "/tmp/premortem-cleared-"
HEADLESS_TOKEN_PATH = Path("/run/agy-surface-clear.json")
TMP_SCRATCH_ROOT = "/tmp"
MAX_TOKEN_BYTES = 4096
TOKEN_MAX_AGE = 7200
TOKEN_FUTURE_SKEW = 60


def _sandbox_loadable(rule: str) -> bool:
    """Mirror apply_permissions.py:_sandbox_loadable exactly."""
    name, _, rest = rule.partition("(")
    if name in ("command", "mcp"):
        return True
    if not rest.endswith(")"):
        return False
    path = rest[:-1]
    return path.startswith("/") and not any(c in path for c in GLOB_CHARS)


def load_dropped_rules(permissions_path: Path, *, include_sandbox_rules: bool = False) -> list[tuple[str, str]]:
    """Load file denies omitted by for_agy(), or all file denies for Codex."""
    data = json.loads(Path(permissions_path).read_text(encoding="utf-8"))
    deny = data.get("deny")
    if not isinstance(deny, list):
        raise ValueError("permissions.json missing 'deny' list")
    out: list[tuple[str, str]] = []
    for rule in deny:
        if not isinstance(rule, str) or (not include_sandbox_rules and _sandbox_loadable(rule)):
            continue
        kind, sep, rest = rule.partition("(")
        if not sep or not rest.endswith(")"):
            continue
        if kind in ("read_file", "write_file"):
            pat = rest[:-1]
            if pat:
                out.append((kind, pat))
    if not out:
        raise ValueError("no applicable file deny rules found in permissions.json")
    return out


def load_surfaces(permissions_path: Path) -> dict:
    """Return the surface-matching configuration from permissions.json."""
    data = json.loads(Path(permissions_path).read_text(encoding="utf-8"))
    surfaces = data.get("surfaces")
    if not isinstance(surfaces, dict) or not surfaces:
        raise ValueError("permissions.json missing 'surfaces' config")
    return surfaces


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
    if pat.startswith("/") and not any(c in pat for c in GLOB_CHARS):
        prefix = pat.rstrip("/")
        return posix == prefix or posix.startswith(prefix + "/")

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


def _is_token_path(path_str: str) -> bool:
    posix = path_str.replace("\\", "/")
    if posix.startswith("/tmp/premortem-cleared-") or posix == "/tmp/premortem-cleared":
        return True
    if posix == "/run/agy-surface-clear.json":
        return True
    return posix.startswith(INTERACTIVE_TOKEN_PREFIX) or posix == str(HEADLESS_TOKEN_PATH)


def _has_dir_segment(posix_path: str, dirs: list[str], *, case_sensitive: bool = False) -> bool:
    check = posix_path if case_sensitive else posix_path.lower()
    padded = check.rstrip("/") + "/"
    return any(
        f"/{(d if case_sensitive else d.lower()).strip('/')}/" in padded
        for d in dirs if d
    )


def _is_test_module(posix: str, base: str, cfg: dict) -> bool:
    if not isinstance(cfg, dict):
        return False
    if _has_dir_segment(posix, cfg.get("exclude_dirs") or [], case_sensitive=True):
        return False
    if not _has_dir_segment(posix, cfg.get("include_dirs") or [], case_sensitive=True):
        return False
    return any(fnmatch.fnmatchcase(base, g) for g in (cfg.get("basename_globs") or []))


def is_surface(path_str: str, surfaces: dict) -> bool:
    """Return True when path_str matches the surface-write list from permissions.json."""
    posix = path_str.replace("\\", "/")
    base_cs = PurePosixPath(posix).name
    lower = posix.lower()
    base = PurePosixPath(lower).name
    if not base:
        return False
    if base in {b.lower() for b in (surfaces.get("always_basenames") or [])}:
        return True
    if any(lower.endswith(ext.lower()) for ext in (surfaces.get("always_extensions") or [])):
        return True
    if _has_dir_segment(lower, surfaces.get("always_dirs") or []):
        return True
    if _is_test_module(posix, base_cs, surfaces.get("test_module_exempt") or {}):
        return False
    if any(lower.endswith(ext.lower()) for ext in (surfaces.get("extensions") or [])):
        return True
    if base in {b.lower() for b in (surfaces.get("basenames") or [])}:
        return True
    if any(base.startswith(p.lower()) for p in (surfaces.get("basename_prefixes") or [])):
        return True
    if _has_dir_segment(lower, surfaces.get("dirs") or []):
        return True
    return False


def _is_tmp_scratch_exempt(candidates: list[str]) -> bool:
    # ~/.cache/agy-scratch is deliberately NOT exempt (Codex review of #644, 2026-12-11): it
    # persists and sandbox-run mounts it next to a writable checkout, so an uncleared job
    # could stage a .py there and run it to write repo surfaces the hook never sees.
    if not TMP_SCRATCH_ROOT:
        return False
    tmp_parts = Path(TMP_SCRATCH_ROOT).parts
    real_parts = Path(candidates[-1]).parts
    if len(real_parts) <= len(tmp_parts) or real_parts[:len(tmp_parts)] != tmp_parts:
        return False
    for cand in candidates:
        if _is_token_path(cand):
            return False
        if _has_dir_segment(cand.replace("\\", "/").lower(), [".config/uj-guards"]):
            return False
    return True


def _read_regular_json(path: Path, *, check_uid: bool = False) -> dict | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > MAX_TOKEN_BYTES:
            return None
        if check_uid and hasattr(os, "getuid") and st.st_uid != os.getuid():
            return None
        raw = os.read(fd, MAX_TOKEN_BYTES)
    except OSError:
        return None
    finally:
        os.close(fd)
    if not raw:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _valid_ts(ts: object, now: float) -> bool:
    if isinstance(ts, bool) or not isinstance(ts, int):
        return False
    if ts < 0 or ts > now + TOKEN_FUTURE_SKEW:
        return False
    return (now - ts) <= TOKEN_MAX_AGE


def _has_interactive_clearance(conversation_id: str, now: float) -> bool:
    if not conversation_id or "/" in conversation_id or "\\" in conversation_id or conversation_id in (".", ".."):
        return False
    token_path = Path(f"{INTERACTIVE_TOKEN_PREFIX}{conversation_id}")
    data = _read_regular_json(token_path, check_uid=True)
    if not data or data.get("status") != "PRE-MORTEM-COMPLETE":
        return False
    return _valid_ts(data.get("ts"), now)


def _is_under(path_str: str, root_str: str) -> bool:
    try:
        return Path(path_str).is_relative_to(Path(root_str))
    except ValueError:
        return False


def _headless_clearance_miss(target_real: str, now: float) -> str | None:
    """None when the job's headless clearance covers target_real, else why it doesn't.

    The clearance file is written per job by ask_agy (edits=True) and ro-bound into that job's
    jail only, so its root is the scope. The hook's cwd is not checked: agy sends it as
    `cwd,omitempty`, and on 2026-12-10 two edits=True jobs (rhcsa-lab, QF) were denied because
    the payload had no usable cwd, while the same file and target passed with one."""
    data = _read_regular_json(Path(HEADLESS_TOKEN_PATH), check_uid=False)
    if not data:
        return f"no clearance file at {HEADLESS_TOKEN_PATH} (job not run with edits=True)"
    if data.get("status") != "CALLER-CLEARED":
        return "clearance file has the wrong status"
    if not _valid_ts(data.get("ts"), now):
        return f"clearance expired (older than {TOKEN_MAX_AGE}s) or has a bad timestamp"
    root = data.get("root")
    if not isinstance(root, str) or not root.strip():
        return "clearance file has no root"
    root_real = os.path.realpath(root)
    if root_real == "/":
        return "clearance root is /"
    if not _is_under(target_real, root_real):
        return f"target is outside the cleared root {root_real}"
    return None


def _has_headless_clearance(target_real: str, cwd: str, now: float) -> bool:
    return _headless_clearance_miss(target_real, now) is None


def _has_surface_clearance(target_real: str, cwd: str, conversation_id: str) -> bool:
    now = time.time()
    return (
        _has_interactive_clearance(conversation_id, now)
        or _has_headless_clearance(target_real, cwd, now)
    )


def _surface_deny_reason(raw_path: str, conversation_id: str, target_real: str = "") -> str:
    cid = conversation_id or "<conversationId>"
    why = _headless_clearance_miss(target_real, time.time()) if target_real else None
    return (
        f"Blocked write to surface {raw_path!r} without clearance. "
        # Inline Python that names a script counts as a write; on 2026-12-22 a review job lost
        # four checks to that and never learned that /tmp was open to it.
        + (f"Throwaway check script? Write it to a file under {TMP_SCRATCH_ROOT} and run it from there. "
           if TMP_SCRATCH_ROOT else "")
        + f"Interactive: run /pre-mortem to write {INTERACTIVE_TOKEN_PREFIX}{cid} (valid 2h). "
        f"Headless: run via ask_agy(..., edits=True) with {HEADLESS_TOKEN_PATH} bound."
        + (f" Headless check: {why}." if why else "")
    )


def _surface_write_denial(
    raw_path: str, candidates: list[str], cwd: str, surfaces: dict,
    conversation_id: str, interactive_only: bool,
) -> str | None:
    if not any(is_surface(candidate, surfaces) for candidate in candidates):
        return None
    if interactive_only:
        if not _has_interactive_clearance(conversation_id, time.time()):
            session = conversation_id or "<session_id>"
            return (
                f"Blocked write to surface {raw_path!r} without clearance. "
                f"Run /pre-mortem to authorize {INTERACTIVE_TOKEN_PREFIX}{session} (valid 2h)."
            )
    elif not _is_tmp_scratch_exempt(candidates):
        if not _has_surface_clearance(candidates[-1], cwd, conversation_id):
            return _surface_deny_reason(raw_path, conversation_id, candidates[-1])
    return None


def _check_path(
    tool_name: str,
    raw_path: str,
    cwd: str,
    rules: list[tuple[str, str]],
    protected: set[str],
    surfaces: dict,
    conversation_id: str = "",
    *,
    interactive_only: bool = False,
) -> str | None:
    """Return a denial reason if raw_path violates a dropped deny rule, self-protection, or surface guard."""
    try:
        candidates = _candidate_paths(raw_path, cwd, require_cwd_for_relative=True)
    except ValueError as exc:
        return f"Fail-closed: {exc}"

    if tool_name in WRITE_TOOLS:
        for cand in candidates:
            if cand in protected:
                return f"Blocked write to protected guard/policy file: {raw_path}"
            if _is_token_path(cand):
                return f"Blocked write to clearance token path: {raw_path}"

    for kind, pat in rules:
        if kind == "write_file" and tool_name not in WRITE_TOOLS:
            continue
        # read_file deny patterns also block edit_file/write_file so restricted files cannot be probed or clobbered.
        for cand in candidates:
            if _matches_pattern(cand, pat):
                return f"Blocked by permissions.json deny rule {kind}({pat}): {raw_path}"

    if tool_name in WRITE_TOOLS:
        return _surface_write_denial(raw_path, candidates, cwd, surfaces, conversation_id, interactive_only)
    return None


READ_COMMANDS = frozenset(
    "cat head tail less more wc stat diff cmp ls pwd echo printf true false cd test [ "
    "basename dirname realpath readlink".split()
)


def _plain_search(words: list[str]) -> bool:
    verb = os.path.basename(words[0])
    return verb in {"grep", "egrep", "fgrep"} or (verb == "rg" and not any(
        arg.partition("=")[0] in {"--pre", "--pre-glob", "--hostname-bin"}
        for arg in words[1:]
    ))


def _read_only(words: list[str], nested: str | None) -> bool:
    verb = os.path.basename(words[0])
    args = words[1:]
    if verb == "sed":
        return (len(args) >= 2 and args[0] == "-n"
                and re.fullmatch(r"(?:[0-9]+(?:,[0-9]+|,\$)?|\$)?p", args[1]) is not None
                and all(not arg.startswith("-") for arg in args[2:]))
    if verb == "file":
        return not any(arg == "--compile" or re.fullmatch(r"-[a-zA-Z]*C.*", arg) for arg in args)
    if verb == "tree":
        return not any(arg.startswith("-o") or arg.partition("=")[0] == "--output" for arg in args)
    if verb == "find":
        return not set(args).intersection({
            "-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls",
        })
    if verb == "git":
        if args[:1] == ["grep"] and any(arg.startswith("-O") for arg in args):
            return False
        return bool(args) and args[0] in {"log", "diff", "show", "status", "blame", "ls-files", "grep"} and not any(
            arg.startswith("-o") or arg.partition("=")[0] in {
                "--output", "--ext-diff", "--textconv", "--open-files-in-pager",
            } for arg in args[1:]
        )
    # Direct shell/eval invocations inherit the recursively checked command's intent.
    if verb == "eval" or verb in SHELLS - {"su"}:
        return nested is not None
    return verb in READ_COMMANDS


def _segment_writes(words: list[str]) -> bool:
    if words and os.path.basename(words[0]) == "find":
        if any(w in {"-delete", "-fls"} or w.startswith("-fprint") for w in words):
            return True
    seen_editor = seen_curl = False
    for i, word in enumerate(words):
        verb = os.path.basename(word.removeprefix("--pre="))
        if verb in WRITE_VERBS:
            return True
        if verb == "git" and i + 1 < len(words) and words[i + 1] in GIT_WRITES:
            return True
        if seen_editor and re.fullmatch(r"--in-place(?:=.*)?|-[a-zA-Z]*i.*", word):
            return True
        if seen_curl and (word.startswith("-o") or word in {"--output", "-O", "--remote-name"}):
            return True
        seen_editor |= verb in {"sed", "perl", "ruby"}
        seen_curl |= verb == "curl"
    return False


def _nested_command(words: list[str]) -> str | None:
    shell = False
    for i, word in enumerate(words):
        verb = os.path.basename(word)
        if verb == "eval":
            return " ".join(words[i + 1:])
        if shell and re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", word):
            return words[i + 1] if i + 1 < len(words) else None
        shell |= verb in SHELLS
    return None


def _fallback_tokens(cmd: str) -> list[tuple[str, bool]]:
    return [(word, True) for word in re.split(r"""[\s'"\\;&|<>()`]+""", cmd)]


def _script_operand(words: list[str]) -> int | None:
    if not re.fullmatch(r"python(?:3|\d+\.\d+)?|bash|sh|zsh|dash|ksh|node|perl|ruby",
                        os.path.basename(words[0])):
        return None
    for i, arg in enumerate(words[1:], 1):
        if not arg.startswith("-") or arg == "-":
            return i
        if arg == "--":
            return i + 1 if i + 1 < len(words) else None
        if (arg.partition("=")[0] in {"--eval", "--command"}
                or re.fullmatch(r"-[a-zA-Z]*[ceEm].*", arg)):
            return None
    return None


def _command_tokens(cmd: str, depth: int = 0, *, read_only_allowlist: bool = True) -> list[tuple[str, bool | None]]:
    """None marks script operands that stay read-only even in a compound command."""
    if depth > 5:
        return _fallback_tokens(cmd)
    result = []
    words = []
    positions = []
    redirect = None
    write_intent = False
    for match in SHELL_LEXEME.finditer(cmd):
        if match["invalid"]:
            # An unfinished quote or escape makes segment boundaries unreliable.
            return _fallback_tokens(cmd)
        if match["redirect"]:
            redirect = match["redirect"]
        elif match["word"]:
            word = shlex.split(match["word"])[0]
            target = redirect is not None and not (redirect in {">&", "<&"} and word.isdecimal())
            result.append((word, target))
            if redirect is None and (words or not re.match(r"[A-Za-z_][A-Za-z_0-9]*=", match["word"])):
                words.append(word)
                positions.append(len(result) - 1)
            redirect = None
        elif match["separator"] is not None:
            if not words or _plain_search(words):
                words.clear()
                positions.clear()
                redirect = None
                continue
            # Substitutions and loops can separate a writer from its operands.
            nested = _nested_command(words)
            script = _script_operand(words)
            if script is not None:
                result[positions[script]] = (words[script], None)
            write_intent |= _segment_writes(words) or (read_only_allowlist and not _read_only(words, nested))
            if os.path.basename(words[0]) == "sed" and write_intent:
                for arg in words[1:]:
                    result.extend((part, True) for part in arg.split())
            if os.path.basename(words[0]) in {"git", "tree"}:
                for arg in words[1:]:
                    if arg.startswith("--output="):
                        result.append((arg.partition("=")[2], True))
                    elif arg.startswith("-o") and len(arg) > 2:
                        result.append((arg[2:], True))
            if nested is not None:
                tokens = _command_tokens(nested, depth + 1, read_only_allowlist=read_only_allowlist)
                result.extend(tokens)
                write_intent |= any(write for _, write in tokens)
            # Attached output paths would otherwise be skipped as options.
            for i, word in enumerate(words):
                if os.path.basename(word) == "curl":
                    result.extend(
                        (w[2:], True) for w in words[i + 1:] if w.startswith("-o") and len(w) > 2
                    )
                    break
            words.clear()
            positions.clear()
            redirect = None
    return [(word, None if write is None else write or write_intent) for word, write in result]


def _check_write_token(
    tok: str,
    cwd: str,
    write_rules: list[tuple[str, str]],
    protected: set[str],
    surfaces: dict,
    conversation_id: str,
    *,
    interactive_only: bool = False,
) -> str | None:
    candidates = _candidate_paths(tok, cwd, require_cwd_for_relative=False)
    for cand in candidates:
        if cand in protected:
            return f"Blocked shell write to protected guard/policy file: {tok}"
        if _is_token_path(cand):
            return f"Blocked shell write to clearance token path: {tok}"
    for kind, pat in write_rules:
        for cand in candidates:
            if _matches_pattern(cand, pat):
                return f"Blocked shell write matching {kind}({pat}): {tok}"
    return _surface_write_denial(tok, candidates, cwd, surfaces, conversation_id, interactive_only)


def _check_command(
    cmd: str,
    cwd: str,
    rules: list[tuple[str, str]],
    protected: set[str],
    surfaces: dict,
    conversation_id: str = "",
    *,
    interactive_only: bool = False,
    read_only_allowlist: bool = True,
) -> str | None:
    """Best-effort shell token check against dropped rules and protected guard/policy paths."""
    code_write = bool(SHELL_CODE_WRITE_HINTS.search(cmd))
    read_rules = [(k, p) for k, p in rules if k == "read_file"]
    write_rules = [(k, p) for k, p in rules if k == "write_file"]

    for idx, (tok, write) in enumerate(_command_tokens(cmd, read_only_allowlist=read_only_allowlist)):
        tok_write = write is not None and (code_write or write)
        of_write = tok.startswith("of=") and len(tok) > 3
        if of_write:
            tok = tok[3:]
        if not tok or tok.startswith("-"):
            continue
        if idx == 0 and "/" not in tok and not tok_write and not of_write:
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
            # printf can turn a quoted word into newline-delimited path arguments.
            lines = re.split(r"\\n|\n", tok)
            for path in [tok, *lines] if len(lines) > 1 else [tok]:
                if path:
                    reason = _check_write_token(path, cwd, write_rules, protected, surfaces,
                                                conversation_id, interactive_only=interactive_only)
                    if reason:
                        return reason

    if code_write:
        for piece in re.split(r"[\s'\"(),;=`]+", cmd):
            if not piece or piece.startswith("-"):
                continue
            reason = _check_write_token(piece, cwd, write_rules, protected, surfaces, conversation_id,
                                        interactive_only=interactive_only)
            if reason:
                return reason
    return None


def evaluate(payload: dict, permissions_path: Path) -> dict:
    """Evaluate a PreToolUse hook payload and return the Antigravity decision object."""
    try:
        rules = load_dropped_rules(permissions_path)
        surfaces = load_surfaces(permissions_path)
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
    conversation_id = payload.get("conversationId") if isinstance(payload.get("conversationId"), str) else ""

    if not isinstance(tool_name, str) or not isinstance(args, dict):
        return {"decision": "deny", "reason": "Fail-closed: malformed toolCall name or args"}

    if tool_name in FILE_TOOLS:
        raw_path = args.get("Path") if "Path" in args else args.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            return {"decision": "deny", "reason": f"Fail-closed: {tool_name} missing Path argument"}
        reason = _check_path(tool_name, raw_path, cwd, rules, protected, surfaces, conversation_id)
        if reason:
            return {"decision": "deny", "reason": reason}
        return {"decision": "allow"}

    if tool_name == "run_command":
        cmd = args.get("CommandLine") if "CommandLine" in args else args.get("commandLine")
        if not isinstance(cmd, str):
            return {"decision": "deny", "reason": "Fail-closed: run_command missing CommandLine"}
        try:
            reason = _check_command(cmd, cwd, rules, protected, surfaces, conversation_id)
        except Exception as exc:
            return {"decision": "deny", "reason": f"Fail-closed: command check failed ({exc})"}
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
