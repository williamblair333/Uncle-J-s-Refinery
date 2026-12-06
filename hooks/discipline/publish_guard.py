"""PreToolUse judge for publish-guard.sh: keep invention material from leaving the machine.

QF Stage 3 (anatomy-lab pack, section 5): invention figures are never published by an agent.
Public disclosure can destroy patentability, so there is no approval path in the tool chain;
William publishes by hand after the filing decision. This judge blocks, for anything under a
guarded root (default /opt/proj/anatomy-lab; PUBLISH_GUARD_ROOTS, colon-separated):

  * Anatomy's publish.mjs run from, or on a path in, a guarded root;
  * claude.ai artifact / Claude Docs publishing, Drive uploads and Gmail sends, when the session
    works in a guarded root or the tool input names a path in one;
  * scp / sftp / rsync / rclone with a remote target, when a local operand is in a guarded root
    (or is relative and the cwd is in one);
  * curl / wget uploads (-T, --upload-file, -F/--form @file or <file, -d/--data*/--json @file,
    --post-file, --body-file) of a file in a guarded root, and `@-` stdin uploads from one;
  * gh gist create / gh release upload of a path in a guarded root;
  * python -c / node -e one-liners that mention a guarded root and http(s).

It is defence in depth, not the only control: the repo is private and the agent holds no
publishing credentials. Text it cannot see (an uploader script, an encoded path) gets past it.

Protocol: JSON hook input on stdin. Exit 0 = allow; exit 2 = block, reason on stderr.
Any other exit makes publish-guard.sh fall back to its regex, so it never fails open.
"""
import json
import os
import re
import shlex
import sys

DEFAULT_ROOTS = "/opt/proj/anatomy-lab"

ARTIFACT_PREFIX = "mcp__claude-artifacts__"
# Read-only artifact tools; every other claude-artifacts tool counts as publishing, so a new
# write tool is covered without a code change.
ARTIFACT_READ_ONLY = {
    "get_artifact", "read_artifact", "list_artifacts", "list_files", "read_file", "guide",
    "list_types", "describe_type", "describe_capabilities", "read_declaration", "list_assets",
    "read_asset", "read_comments", "read_all_comments", "read_shared_artifact", "db_get",
    "db_list", "db_query", "db_profiles", "db_rules_get", "db_usage", "db_whoami", "watch",
    "unwatch",
}
OTHER_SEND_TOOLS = {
    "mcp__claude_ai_Claude_Docs__create", "mcp__claude_ai_Claude_Docs__batch",
    "mcp__claude_ai_Claude_Docs__update",
    "mcp__claude_ai_Google_Drive__create_file", "mcp__claude_ai_Google_Drive__update_file",
    "mcp__claude_ai_Google_Drive__copy_file", "mcp__claude_ai_Google_Drive__share_file",
    "mcp__claude_ai_Gmail__send_message", "mcp__claude_ai_Gmail__create_draft",
    "mcp__claude_ai_Gmail__update_draft", "mcp__claude_ai_Gmail__reply",
    "mcp__claude_ai_Gmail__forward",
}

WRAPPERS = {"sudo", "env", "nice", "nohup", "command", "exec", "time", "stdbuf", "ionice"}
# Wrapper options that take a separate value (sudo -u bill, env -u VAR, nice -n 5, ionice -c 2).
WRAPPER_VALUE_OPTS = {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U", "-T", "-n", "-c",
                      "-i", "-o", "-e", "-S", "--user", "--group", "--unset", "--chdir"}
REMOTE_COPIERS = {"scp", "sftp", "rsync", "rclone"}
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
REMOTE = re.compile(r"^(?:[\w.+-]+@)?[\w.-]*[A-Za-z][\w.-]*:(?!//)|^[a-z][\w+.-]*://", re.I)
HTTP = re.compile(r"https?://", re.I)

CURL_FILE_FLAGS = {"-T", "--upload-file"}
CURL_FORM_FLAGS = {"-F", "--form"}
CURL_DATA_FLAGS = {"-d", "--data", "--data-binary", "--data-ascii", "--data-urlencode", "--json"}
WGET_FILE_FLAGS = {"--post-file", "--body-file"}

WHY = ("{reason}. Anatomy-lab holds invention material: publishing or uploading it can destroy "
       "patentability. There is no approval path for an agent: William publishes by hand after "
       "the filing decision (QF Stage 3).")


def roots() -> list[str]:
    raw = os.environ.get("PUBLISH_GUARD_ROOTS") or DEFAULT_ROOTS
    return [os.path.realpath(r) for r in raw.split(":") if r.strip()]


def under(path: str, cwd: str | None) -> bool:
    if not path:
        return False
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        if not cwd:
            return False
        path = os.path.join(cwd, path)
    real = os.path.realpath(path)
    return any(real == r or real.startswith(r + os.sep) for r in roots())


def mentions_root(text: str) -> bool:
    return any(r in text for r in roots())


def strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return []


def judge_tool(name: str, tool_input, cwd: str | None) -> str | None:
    if name.startswith(ARTIFACT_PREFIX):
        if name[len(ARTIFACT_PREFIX):] in ARTIFACT_READ_ONLY:
            return None
    elif name not in OTHER_SEND_TOOLS:
        return None
    if under(cwd or "", None):
        return f"{name} from a session working in a guarded root"
    for s in strings(tool_input):
        if mentions_root(s) or (os.path.isabs(s) and under(s, None)):
            return f"{name} with input naming a path in a guarded root"
    return None


def segments(cmd: str) -> list[list[str]]:
    """Simple commands, split on unquoted ; & | (and && ||) and newlines. ValueError if unparseable."""
    lexer = shlex.shlex(cmd.replace("\n", " ; "), posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    lexer.commenters = "#"
    out, cur = [], []
    for tok in lexer:
        if tok and set(tok) <= set(";&|()"):
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        out.append(cur)
    return out


def strip_prefix(words: list[str]) -> list[str]:
    i = 0
    while i < len(words):
        w = words[i]
        if ASSIGN.match(w):
            i += 1
        elif os.path.basename(w) in WRAPPERS:
            i += 1
            while i < len(words) and (words[i].startswith("-") or ASSIGN.match(words[i])):
                i += 2 if words[i] in WRAPPER_VALUE_OPTS else 1
        elif os.path.basename(w) == "timeout":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            i += 1  # the duration
        else:
            break
    return words[i:]


def flag_values(args: list[str], flags: set[str]) -> list[str]:
    """Values of the given flags, in `-F x`, `-Fx`, `--form x` and `--form=x` forms."""
    vals = []
    for i, a in enumerate(args):
        for f in flags:
            if a == f and i + 1 < len(args):
                vals.append(args[i + 1])
            elif f.startswith("--") and a.startswith(f + "="):
                vals.append(a[len(f) + 1:])
            elif not f.startswith("--") and a.startswith(f) and len(a) > len(f):
                vals.append(a[len(f):])
    return vals


def judge_words(words: list[str], cwd: str | None, cwd_in: bool) -> str | None:
    words = strip_prefix(words)
    if not words:
        return None
    prog = os.path.basename(words[0])
    args = words[1:]

    for w in words:
        if os.path.basename(w) == "publish.mjs" and (cwd_in or under(w, cwd)):
            return "Anatomy publish.mjs on a guarded root"

    if prog in REMOTE_COPIERS:
        operands = [a for a in args if not a.startswith("-")]
        remote = [a for a in operands if REMOTE.match(a)]
        local = [a for a in operands if not REMOTE.match(a)]
        if remote and (any(under(a, cwd) for a in local) or (cwd_in and local)):
            return f"{prog} of a guarded path to a remote target"

    if prog == "curl":
        files = flag_values(args, CURL_FILE_FLAGS)
        for v in flag_values(args, CURL_FORM_FLAGS):
            m = re.search(r"=([@<])(.*?)(?:;|$)", v)
            if m:
                files.append(m.group(2))
        for v in flag_values(args, CURL_DATA_FLAGS):
            if v.startswith("@"):
                files.append(v[1:])
        for f in files:
            if f == "-" and cwd_in:
                return "curl upload of stdin from a guarded root"
            if under(f, cwd):
                return "curl upload of a file in a guarded root"

    if prog == "wget":
        for f in flag_values(args, WGET_FILE_FLAGS):
            if under(f, cwd):
                return "wget upload of a file in a guarded root"

    if prog == "gh" and args[:2] in (["gist", "create"], ["release", "upload"]):
        if any(under(a, cwd) for a in args[2:] if not a.startswith("-")):
            return f"gh {' '.join(args[:2])} of a file in a guarded root"

    if prog.startswith(("python", "node")) and ("-c" in args or "-e" in args):
        code = " ".join(args)
        if (mentions_root(code) or cwd_in) and HTTP.search(code):
            return f"{prog} one-liner sending data over http from or about a guarded root"
    return None


def judge_bash(cmd: str, cwd: str | None) -> str | None:
    cwd_in = under(cwd or "", None)
    for words in segments(cmd):
        reason = judge_words(words, cwd, cwd_in)
        if reason:
            return reason
    return None


def main() -> int:
    data = json.load(sys.stdin)
    name = data.get("tool_name") or ""
    tool_input = data.get("tool_input") or {}
    cwd = data.get("cwd") or None
    if name == "Bash":
        reason = judge_bash(tool_input.get("command") or "", cwd)
    else:
        reason = judge_tool(name, tool_input, cwd)
    if reason:
        print("BLOCKED (publish-guard): " + WHY.format(reason=reason), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # anything unexpected: exit 3, so the wrapper's regex decides
        sys.exit(3)
