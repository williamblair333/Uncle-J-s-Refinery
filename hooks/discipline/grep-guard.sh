#!/usr/bin/env bash
# PreToolUse guard — routes SOURCE-CODE exploration to jcodemunch (token + accuracy
# economy). DENIES reading/searching repo source via grep/egrep/fgrep/rg/ag/ack and
# cat/sed/head/tail. ALLOWS everything else: stdin pipes, log/state/tmp/proc targets,
# non-source files, gitignored files (jcode never indexes them), source files
# OUTSIDE the repo (jcode can't help), in-place edits (sed -i), and ALL output
# redirections / heredocs (writes — incl. the pre-mortem audit sink and clearance-token
# flows).
# Missing jq makes the guard fail closed with a blocking PreToolUse exit 2.
#
# Detection is PER COMMAND-SEGMENT: a source file is only flagged when it is an argument
# to THAT segment's read-tool command. So `pytest a.py | tail -8` is allowed (a.py is
# pytest's arg; tail reads stdin), while `cat a.py | grep x` is denied (cat reads a.py).
# Behaviour is pinned by tests/test_grep_guard.py.
[[ "${GREP_GUARD:-}" == "off" ]] && exit 0  # docs/discipline-hooks.md, "Switch one off"
set -uo pipefail

# Projects root differs by platform: /opt/proj on Linux, /c/opt/proj under Git
# Bash (MSYS maps C:\ to /c). REPO_ROOT drives the "is this path inside the repo
# tree?" test below, so a wrong value does not error — it makes every absolute
# path look external and the guard silently allows what it should deny. Probe
# instead of hardcoding.
# Both spellings are treated as in-repo regardless of which platform we are on:
# the test is a containment check, and denying a path that happens not to exist
# here costs nothing, while missing one silently allows a source read.
PROJ_ROOTS="${UNCLE_J_PROJ_ROOT:+$UNCLE_J_PROJ_ROOT }/opt/proj /c/opt/proj"
# Fallback scope only. Once the payload is parsed, SESSION_ROOT (the git toplevel
# of the session's cwd, see session_repo_root below) replaces it — "this repo" in the
# block message. The projects root stays the fallback so a missing or unusable cwd
# fails closed rather than open.
REPO_ROOTS="$PROJ_ROOTS"
SESSION_ROOT=""   # held apart from the word-split list: a toplevel may contain spaces
ROOTS=()          # the in-repo roots, each in its literal AND symlink-resolved spelling
CWD_REAL=""       # the session's cwd, resolved — anchors relative operands
IN_REPO_REL=""    # set by in_repo(): the matched path relative to its root

# Symlink- and `..`-resolved spelling of an ABSOLUTE path that need not exist
# (`realpath -m`). in_repo() used to be a literal string-prefix test, so repo source
# reached through a symlink (~/.claude/hooks/discipline/grep-guard.sh -> this repo)
# or a `..` hop through an allowed dir (/tmp/../opt/proj/<repo>/x.py) looked
# external. If realpath is missing or fails, return the input unchanged: that is the
# old literal behaviour, never anything looser.
resolve_path() {
  local r
  r=$(realpath -m -- "$1" 2>/dev/null) || r=""
  if [[ "$r" == /* ]]; then printf '%s' "$r"; else printf '%s' "$1"; fi
}

# True when the path — literal OR resolved spelling — is a repo root or below one.
in_repo() {
  local p="$1" rp c r
  IN_REPO_REL=""
  rp=$(resolve_path "$p")
  for c in "$p" "$rp"; do
    for r in "${ROOTS[@]}"; do
      [[ -z "$r" ]] && continue
      if [[ "$c" == "$r" ]]; then IN_REPO_REL=""; return 0; fi
      case "$c" in "$r"/*) IN_REPO_REL="${c#"$r"/}"; return 0 ;; esac
    done
  done
  return 1
}

# True when a recursive search rooted at this path would walk a repo root
# (`grep -rn foo /opt/proj/` from a session in /opt/proj/<repo>).
is_repo_ancestor() {
  local rp r
  rp=$(resolve_path "$1"); rp="${rp%/}"
  for r in "${ROOTS[@]}"; do
    [[ -z "$r" ]] && continue
    [[ -z "$rp" ]] && return 0                       # "/" itself
    case "$r" in "$rp"/*) return 0 ;; esac
  done
  return 1
}

# Absolute spelling of a path operand, or nothing when it can't be known. `~` and
# `~/…` expand to $HOME (the guard sees the RAW command); relative operands are
# anchored at the session cwd when there is one. `~user/…` stays unknown.
abs_of() {
  local t="$1"
  case "$t" in
    "~"|"~"/*) t="${HOME:-}${t#\~}" ;;
    "~"*) return 0 ;;
  esac
  if [[ "$t" == /* ]]; then printf '%s' "$t"
  elif [[ -n "$CWD_REAL" ]]; then printf '%s' "$CWD_REAL/$t"
  fi
}

# True when the operand resolves to an existing regular file inside a repo root
# that git reports as ignored (not tracked, not force-added).
is_gitignored_file() {
  local t="$1" a rp rdir
  a=$(abs_of "$t"); [[ -z "$a" ]] && return 1
  rp=$(realpath -- "$a" 2>/dev/null) || return 1
  if command -v cygpath >/dev/null 2>&1; then
    rp=$(cygpath -u "$rp" 2>/dev/null) || rp="$rp"
  fi
  [[ -n "$rp" && -f "$rp" ]] || return 1
  in_repo "$rp" || return 1
  rdir=$(dirname -- "$rp" 2>/dev/null) || return 1
  [[ -n "$rdir" && -d "$rdir" ]] || return 1
  git -C "$rdir" check-ignore -q -- "$rp" 2>/dev/null
}

# An allowed (non-source) location, judged on where the path LANDS: the literal
# token must match ALLOWED_RE, and if it resolves into the repo, the repo-relative
# resolved remainder must match too. So state/x.py stays allowed, while
# /tmp/link.py -> <repo>/scripts/x.py and scripts/hook-blocks/../x.py do not.
# Gitignored regular files inside the repo are also allowed.
allowed_loc() {
  local t="$1" a rp
  if printf '%s' "$t" | grep -qE "$ALLOWED_RE"; then
    a=$(abs_of "$t"); [[ -z "$a" ]] && return 0
    rp=$(resolve_path "$a")
    in_repo "$rp" || return 0
    # realpath drops a trailing slash, and ALLOWED_RE needs one on `state/`.
    local rel="$IN_REPO_REL"
    [[ "$t" == */ || -d "$rp" ]] && rel="$rel/"
    printf '%s' "$rel" | grep -qE "$ALLOWED_RE" && return 0
  fi
  is_gitignored_file "$t"
}

# The guard sees the RAW command, so a glob operand (`docs/*.md`) arrives as a
# literal that names no file. Expand it against the session cwd, one absolute match
# per line. Prints nothing for a non-glob, an unknown cwd or no match (callers then
# use the literal rule, which is never looser). Returns 2 past GLOB_CAP matches:
# callers fail closed rather than walk a huge expansion.
GLOB_CAP=200
glob_matches() {
  local t="$1" a m n=0 out=""
  case "$t" in *[\*\?\[]*) ;; *) return 0 ;; esac
  a=$(abs_of "$t"); [[ -z "$a" ]] && return 0
  set +f
  while IFS= read -r m; do
    n=$((n + 1))
    [[ $n -gt $GLOB_CAP ]] && { set -f; return 2; }
    out+="$m"$'\n'
  done < <(compgen -G "$a" 2>/dev/null)
  set -f
  printf '%s' "$out"
  return 0
}

# True when an absolute path a read tool would open is repo source: in the repo
# (literal or resolved) with a source extension on either spelling, and not in an
# allowed location. With $2 = recursive, a directory (or anything that isn't a
# regular file) inside or above the repo counts too, since -r walks it.
reads_repo_source() {
  local p="$1" mode="${2:-}" rp
  allowed_loc "$p" && return 1
  rp=$(resolve_path "$p")
  if [[ -f "$rp" ]]; then
    { printf '%s' "$p" | grep -qE "$SRC_EXT" || printf '%s' "$rp" | grep -qE "$SRC_EXT"; } || return 1
    in_repo "$p" || in_repo "$rp"
    return
  fi
  [[ "$mode" == recursive ]] || return 1
  in_repo "$p" || in_repo "$rp" || is_repo_ancestor "$p"
}

# LOG must point at a directory that exists, so pick the root actually present.
LOG_ROOT=/opt/proj
for _cand in $PROJ_ROOTS; do
  [ -d "$_cand" ] && { LOG_ROOT="$_cand"; break; }
done
LOG="${UJ_HOOK_LOG:-$LOG_ROOT/Uncle-J-s-Refinery/state/hook-blocks.log}"

# >>> hook_log_append — keep byte-identical in every hook that writes hook-blocks.log
#     (tests/test_hook_log.py compares the copies). Inline, not sourced: a hook whose
#     library went missing would fail open.
# One record per line, and text only: GNU grep treats a file holding a NUL byte or
# invalid UTF-8 as binary and prints nothing, so a reviewer reads silence as "no
# blocks". Every C0 control byte and DEL becomes a space; invalid UTF-8 (`head -c`
# cutting a multibyte character) is dropped. Past HOOK_LOG_MAX_BYTES the log is
# ARCHIVED to <log>.YYYYMMDD, never truncated: it is not reconstructible. The rename
# is atomic, a writer still holding the old file lands in the archive, `mv -n` never
# overwrites one, and a mkdir lock (broken after 60 s) keeps rotations single-file.
hook_log_append() {
  local log=$1 rec=$2 max=${HOOK_LOG_MAX_BYTES:-1048576} clean size lock arch
  rec=$(printf '%s' "$rec" | LC_ALL=C tr '\000-\037\177' ' ')
  if command -v iconv >/dev/null 2>&1; then
    clean=$(printf '%s' "$rec" | iconv -c -f UTF-8 -t UTF-8 2>/dev/null)
    [[ -n "$clean" ]] && rec=$clean
  fi
  if [[ -f "$log" ]]; then
    size=$(wc -c < "$log" 2>/dev/null | tr -dc '0-9')
    if [[ -n "$size" && "$size" -gt "$max" ]]; then
      lock="$log.rotate.lock"
      if [[ -d "$lock" && -n "$(find "$lock" -maxdepth 0 -mmin +1 2>/dev/null)" ]]; then
        rmdir "$lock" 2>/dev/null
      fi
      if mkdir "$lock" 2>/dev/null; then
        size=$(wc -c < "$log" 2>/dev/null | tr -dc '0-9')
        if [[ -n "$size" && "$size" -gt "$max" ]]; then
          arch="$log.$(date +%Y%m%d)"
          [[ -e "$arch" ]] && arch="$log.$(date +%Y%m%d-%H%M%S)-$$"
          [[ -e "$arch" ]] || mv -n -- "$log" "$arch" 2>/dev/null
        fi
        rmdir "$lock" 2>/dev/null
      fi
    fi
  fi
  printf '%s\n' "$rec" >> "$log" 2>/dev/null || true
}
# <<< hook_log_append

# Claude Code blocks the tool call and shows stderr on PreToolUse exit 2.
if ! command -v jq >/dev/null 2>&1; then
  echo "grep-guard: jq not found on PATH — guard cannot evaluate commands" >&2
  echo "install jq (apt install jq) or the guard blocks every call" >&2
  exit 2
fi

emit_deny() {
  local decision
  if ! decision=$(jq -n --arg r "$1" '{
    "hookSpecificOutput": {
      "hookEventName": "PreToolUse",
      "permissionDecision": "deny",
      "permissionDecisionReason": $r
    }
  }') || [[ -z "$decision" ]]; then
    decision='{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"Blocked by grep-guard after jq failed to emit the decision."}}'
  fi
  # Keep a broken stdout pipe from terminating the hook before it can exit 2.
  (printf '%s\n' "$decision") || exit 2
  exit 0
}

if ! INPUT=$(cat) || ! input_type=$(jq -e 'type=="object"' <<< "$INPUT" 2>/dev/null) \
    || [[ "$input_type" != true ]]; then
  echo "grep-guard: cannot validate input as a single JSON object with jq" >&2
  exit 2
fi
if ! CMD=$(jq -r '.tool_input.command // empty' <<< "$INPUT" 2>/dev/null) || \
    ! SESSION_ID=$(jq -r '.session_id // "unknown"' <<< "$INPUT" 2>/dev/null) || \
    ! _cwd=$(jq -r '.cwd // empty' <<< "$INPUT" 2>/dev/null); then
  echo "grep-guard: jq failed to read input fields" >&2
  exit 2
fi

# Scope "the repo" to the session's own repo: jcodemunch serves the project being
# worked on, so another project's source read from this session is "outside the
# repo" (2026-10-16: /opt/proj/voice-line reads from a Refinery session were denied).
# Git Bash prints the toplevel as C:/..., which never prefix-matches the /c/...
# spelling of a command's paths and would make every path look external — fail
# open. cygpath -u normalises it; anything that still isn't absolute is discarded.
session_repo_root() {
  local cwd="$1" top
  [[ -n "$cwd" && -d "$cwd" ]] || return 1
  top=$(git -C "$cwd" rev-parse --show-toplevel 2>/dev/null) || return 1
  if command -v cygpath >/dev/null 2>&1; then
    top=$(cygpath -u "$top" 2>/dev/null) || return 1
  fi
  [[ "$top" == /?* ]] || return 1
  printf '%s' "$top"
}
SESSION_ROOT=$(session_repo_root "$_cwd") || SESSION_ROOT=""

if [[ -n "$SESSION_ROOT" ]]; then
  ROOTS=("$SESSION_ROOT" "$(resolve_path "$SESSION_ROOT")")
else
  for _r in $REPO_ROOTS; do ROOTS+=("$_r" "$(resolve_path "$_r")"); done
fi

# The session cwd, resolved the same way, so relative operands can be resolved
# against it. Unknown cwd leaves relative operands judged as before (in-repo).
if [[ -n "$_cwd" && -d "$_cwd" ]]; then
  if command -v cygpath >/dev/null 2>&1; then _cwd=$(cygpath -u "$_cwd" 2>/dev/null) || _cwd=""; fi
  [[ "$_cwd" == /* ]] && CWD_REAL=$(resolve_path "$_cwd")
fi
unset _cwd _r

log_entry() { hook_log_append "$LOG" "$(date '+%Y-%m-%d %H:%M:%S') $*"; }

[[ -z "${CMD:-}" ]] && exit 0

ALLOWED_RE='(/tmp/|/proc/|/var/log/|(^|[^[:alnum:]_])state/|\.log([^[:alnum:]]|$)|\.code-index|hook-blocks)'
SRC_EXT='\.(py|sh|bash|js|mjs|cjs|jsx|ts|tsx|go|rs|rb|php|java|c|h|cpp|hpp|swift|kt|lua|pl)([^[:alnum:]]|$)'
# What an --include filter may name and still be prose or data. An extension on neither list (.sql, .cs) is
# refused: SRC_EXT doesn't know every language. PROSE_EXT in the analyzer below is the same list.
PROSE_EXT='\.(md|markdown|rst|adoc|org|txt|text|log|csv|tsv|json|jsonl|ndjson|ya?ml|toml|ini|cfg|conf|lock|patch|diff)$'

# ── Prefilter ─────────────────────────────────────────────────────────────────
# PreToolUse fires on EVERY Bash call; python3 startup (~15 ms) is paid only when the
# command could read something. Quotes, backslashes and newlines are deleted first
# (bash reads `c'a't`, `c\at` and a `ca\<newline>t` continuation as `cat`), and `$`,
# backticks and `<` skip the shortcut: `$(echo cat)`, `$X` and `done < x.py` produce
# or perform a read the raw text does not spell. Pure bash — no external binary whose
# absence could read as "no match".
case "$CMD" in
  *'$'*|*'`'*|*'<'*) ;;
  *)
    _flat=${CMD//[\\\"\']/}; _flat=${_flat//$'\n'/}
    if ! [[ "$_flat" =~ (^|[^[:alnum:]_])(e?grep|fgrep|cat|tac|nl|less|more|bat|batcat|head|tail|sed|rg|ag|ack)([^[:alnum:]_]|$) ]]; then
      exit 0
    fi ;;
esac

# ── THE ANALYZER (2026-10-23) ─────────────────────────────────────────────────
# The legacy scan below split the RAW command on spaces and on & | ; with no idea of
# quoting or of where the shell actually is. Two classes of error followed:
#   * false positives — `grep -e 'uv run example.py' f.md` read `example.py'` as a
#     file; `cd /tmp/x && cat a.py` judged a.py against the SESSION cwd;
#     `S=/tmp/…; cat $S/a.py` could not see that $S is /tmp
#   * false negatives — `cat "scripts/x.py"`-style tricks were caught only by luck,
#     and `echo "$(cat x.py)"`, `sudo cat x.py`, `bash -c 'cat x.py'`,
#     `eval cat x.py`, `grep -ex x.py` (pattern given by -e, x.py the FILE),
#     `grep -d recurse foo .`, `cat < x.py` and `ls | rg foo scripts/` were allowed,
#     and any command holding `<<` was allowed outright (`cat x.py; : <<X`).
# The analyzer lexes the command the way bash does (quoting, escapes, $( ), ` `,
# <( ), heredocs, comments), follows cd/pushd/subshells/literal VAR=value
# assignments, unwraps sudo/env/xargs/timeout/… and sh -c / eval / heredoc-fed
# shells, parses grep/sed/head/tail/cat/rg option syntax, and prints one record per
# path a read tool would open:
#     F <cwd> <path>   read as a file           R <cwd> <path>   walked recursively
#     C <cwd>          the cwd itself walked    D <why>          deny outright
# <cwd> is one POSSIBLE working directory (empty = unknown); a path that is unsafe
# under ANY possible cwd is denied. The bash helpers above judge each record, so
# symlink/`..`/glob/allowed-location handling is shared with the legacy path.
# Where the shell's state can't be known the analyzer assumes the worst: a cd that
# may fail leaves BOTH directories possible; a variable it can't resolve makes the
# word dynamic, and a dynamic word with a source extension is denied.
# Exit 0 = records printed (possibly none). Anything else — python3 absent, a parse
# failure (exit 3), a crash — falls back to the legacy scan, after the analyzer's
# own whole-text check for an unparseable command (exit 2 = deny).
# RESIDUAL (accepted; this is a token-routing guard, not a sandbox): interpreters
# (`python3 -c "open('x.py')"`, awk, less, nl, …), git show/grep, a command held in
# a variable or array, code produced at run time (base64 | bash), and an xargs/find
# whose file list arrives on stdin from an untraceable producer and is judged by cwd.
IFS= read -r -d '' GG_PROG <<'PY' || true
import codecs, fnmatch, os, posixpath, re, sys

cmd = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")
SESSION_CWD = sys.argv[1] if len(sys.argv) > 1 else ""
REPO_ROOTS = [r.rstrip("/") for r in sys.argv[2:] if r] if len(sys.argv) > 2 else []
HOME = os.environ.get("HOME", "")


def is_gitignored_file(path, cwds):
    import subprocess   # lazy: ~10 ms, paid only when a source operand needs the check
    if not path or "\x00" in path or "\x01" in path:
        return False
    if path == "~" or path.startswith("~/"):
        path = (HOME + path[1:]) if HOME else path
    if posixpath.isabs(path):
        candidates = [path]
    else:
        candidates = []
        for c in (cwds or {SESSION_CWD}):
            base_dir = c if c else SESSION_CWD
            if base_dir:
                candidates.append(posixpath.join(base_dir, path))
            else:
                return False
    if not candidates:
        return False
    for cand in candidates:
        try:
            rp = os.path.realpath(cand)
            if not os.path.isfile(rp):
                return False
            if REPO_ROOTS:
                if not any(rp == r or rp.startswith(r + "/") for r in REPO_ROOTS):
                    return False
            else:
                top = subprocess.run(["git", "-C", os.path.dirname(rp), "rev-parse", "--show-toplevel"],
                                     capture_output=True, timeout=0.5)
                if top.returncode != 0:
                    return False
            rdir = os.path.dirname(rp)
            if not rdir or not os.path.isdir(rdir):
                return False
            r = subprocess.run(["git", "-C", rdir, "check-ignore", "-q", "--", rp],
                               capture_output=True, timeout=0.5)
            if r.returncode != 0:
                return False
        except Exception:
            return False
    return True

DYN = "\x00"                       # text bash computes at run time
VO, VC = "\x01", "\x02"            # \x01NAME\x02 = an unresolved $NAME
MAX_DEPTH = 8
CAT_LIKE = {"cat", "tac", "nl", "less", "more", "bat", "batcat"}
READ_TOOLS = {"grep", "egrep", "fgrep", "head", "tail", "sed", "rg", "ag", "ack"} | CAT_LIKE
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash", "mksh", "yash", "busybox"}
OPEN_KW = {"if", "while", "until", "for", "case", "select"}
CLOSE_KW = {"fi", "done", "esac"}
SKIP_KW = {"then", "else", "elif", "do", "!", "{", "}", "time", "coproc", "in"}
SRC_EXT = re.compile(r"\.(py|sh|bash|js|mjs|cjs|jsx|ts|tsx|go|rs|rb|php|java|c|h|cpp|hpp|swift|kt|lua|pl)([^A-Za-z0-9]|$)")
PROSE_EXT = re.compile(r"\.(md|markdown|rst|adoc|org|txt|text|log|csv|tsv|json|jsonl|ndjson|ya?ml|toml|ini|cfg|conf|lock|patch|diff)$")  # the same list as the shell half
ALLOWED = re.compile(r"(/tmp/|/proc/|/var/log/|(^|[^A-Za-z0-9_])state/|\.log([^A-Za-z0-9]|$)|\.code-index|hook-blocks)")
ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)$", re.S)
LOOSE_TOOL = re.compile(r"(^|[^A-Za-z0-9_])(e?grep|fgrep|cat|tac|nl|less|more|bat|batcat|head|tail|sed|rg|ag|ack)([^A-Za-z0-9_]|$)")


class Unparseable(Exception):
    pass


class TooDeep(Exception):
    pass


def loose(text):
    """A read tool and a source-looking name anywhere in the text — the fail-closed
    check for text whose execution the lexer cannot see."""
    flat = re.sub(r"[\\\"'\n]", "", text)
    return bool(LOOSE_TOOL.search(flat) and SRC_EXT.search(flat))


FUNC_NAME = re.compile(r"(?:^|[;&|({\s])(?:function\s+([A-Za-z_][\w.:-]*)\s*(?:\(\s*\))?|([A-Za-z_][\w.:-]*)\s*\(\s*\))\s*")
ASSIGN_VAL = re.compile(r"(?:^|[;&|({\s])(?:export\s+|local\s+|readonly\s+|declare\s+(?:-\w+\s+)*)?[A-Za-z_]\w*\+?=(\S*)")


def function_reach(text):
    """Text that can reach a defined function's commands: each body, the arguments of
    each call, and every variable assignment. None when a body can't be cut out (the
    caller then falls back to the whole text — fail closed)."""
    names, parts = [], []
    for m in FUNC_NAME.finditer(text):
        name = m.group(1) or m.group(2)
        i = m.end()
        if i >= len(text) or text[i] not in "{(":
            return None
        opener, closer = text[i], "}" if text[i] == "{" else ")"
        depth, j = 0, i
        while j < len(text):
            if text[j] == opener:
                depth += 1
            elif text[j] == closer:
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if depth != 0:
            return None
        if re.search(r"(^|[;&|({\s])(cd|pushd|popd)(\s|;|$)", text[i + 1:j]):
            return None      # a body that moves the cwd changes how later reads resolve
        names.append(name)
        parts.append(text[i + 1:j])
    if not names:
        return None
    for n in names:
        for m in re.finditer(r"(?:^|[;&|(`{\s])" + re.escape(n) + r"[ \t]+([^;&|\n)]*)", text):
            parts.append(m.group(1))
    parts.extend(ASSIGN_VAL.findall(text))
    return "\n".join(parts)


# A whole word that is a path to a source file (`x.py`, `scripts/a.sh`), not Lua or
# Python text that merely contains `.c` or `.h`.
SRC_PATH = re.compile(r"^[\w.~/+@%-]*\.(py|sh|bash|js|mjs|cjs|jsx|ts|tsx|go|rs|rb|php|java|c|h|cpp|hpp|swift|kt|lua|pl)$")


def function_parts(text):
    """(bodies, call arguments + assignment values) for every defined function, or None
    when a body can't be cut out (same rules as function_reach)."""
    whole = function_reach(text)
    if whole is None:
        return None
    bodies = []
    for m in FUNC_NAME.finditer(text):
        i = m.end()
        opener, closer = text[i], "}" if text[i] == "{" else ")"
        depth, j = 0, i
        while j < len(text):
            if text[j] == opener:
                depth += 1
            elif text[j] == closer:
                depth -= 1
                if depth == 0:
                    break
            j += 1
        bodies.append(text[i + 1:j])
    rest = whole
    for b in bodies:
        rest = rest.replace(b, " ", 1)
    return "\n".join(bodies), rest


def base(word):
    b = word.replace("\\", "/").rsplit("/", 1)[-1]
    return b[:-4] if b.lower().endswith(".exe") else b


# ── Lexer (bash quoting; shared shape with push-guard.sh's) ────────────────────
class Lexer:
    """Produces a flat item list: ("cmd", rec) | ("op", ";"|"&&"|"||"|"|"|"&")
    | ("open",) | ("close",). rec = {"words", "in", "stdin"}. Substitution bodies
    appear as open … close around their commands, before the command using them."""

    def __init__(self, s, depth):
        if depth > MAX_DEPTH:
            raise TooDeep()
        self.s, self.n, self.depth = s, len(s), depth
        self.items = []
        self.nest = 0
        self.funcdef = False
        self.substitutions = {}

    def run(self):
        self.parse(0, None)
        return self.items

    def sub(self, i):
        self.nest += 1
        if self.nest > 64:
            raise TooDeep()
        self.items.append(("open",))
        try:
            j = self.parse(i, ")")
        finally:
            self.nest -= 1
        self.items.append(("close",))
        return j

    def substitution(self, i, buf, quoted=False):
        start = len(self.items)
        end = self.sub(i)
        token = DYN + "sub" + str(start) + DYN
        body = self.items[start + 1:-1]
        while body and body[-1] == ("op", ";"):
            body.pop()
        if len(body) == 1 and body[0][0] == "cmd":
            self.substitutions[token] = (body[0][1], quoted)
            buf.append(token)
        else:
            buf.append(DYN)
        return end

    def backtick(self, i, buf):
        s, n, out = self.s, self.n, []
        while i < n:
            c = s[i]
            if c == "\\" and i + 1 < n and s[i + 1] in "`$\\":
                out.append(s[i + 1]); i += 2; continue
            if c == "`":
                inner = Lexer("".join(out), self.depth + 1)
                self.items.append(("open",))
                self.items.extend(inner.run())
                self.items.append(("close",))
                self.funcdef = self.funcdef or inner.funcdef
                buf.append(DYN)
                return i + 1
            out.append(c); i += 1
        raise Unparseable()

    def var(self, i, buf):
        """At s[i] == '$' (not $( $' $"); returns new i."""
        s, n = self.s, self.n
        j = i + 1
        if j < n and (s[j].isalpha() or s[j] == "_"):
            k = j
            while k < n and (s[k].isalnum() or s[k] == "_"):
                k += 1
            buf.append(VO + s[j:k] + VC)
            return k
        if j < n and (s[j].isdigit() or s[j] in "@*#?$!-"):
            buf.append(DYN)
            return j + 1
        if j < n and s[j] == "{":
            m = re.match(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", s[j:])
            if m:
                buf.append(VO + m.group(1) + VC)
                return j + m.end()
            k = self.dq(j + 1, [], "}")
            buf.append(DYN)
            return k
        buf.append("$")
        return j

    def dq(self, i, buf, stop, end=None):
        s = self.s
        n = self.n if end is None else end
        while i < n:
            c = s[i]
            if stop is not None and c == stop:
                return i + 1
            if c == "\\" and i + 1 < n:
                nx = s[i + 1]
                if nx in '$`"\\\n':
                    if nx != "\n":
                        buf.append(nx)
                    i += 2; continue
                buf.append(c); i += 1; continue
            if c == "$" and i + 1 < n and s[i + 1] == "(":
                i = self.substitution(i + 2, buf, quoted=True); continue
            if c == "$":
                i = self.var(i, buf); continue
            if c == "`":
                i = self.backtick(i + 1, buf); continue
            buf.append(c); i += 1
        if stop is not None:
            raise Unparseable()
        return i

    def heredoc(self, i, rec, delim, quoted, strip):
        s, n, start = self.s, self.n, i
        body_end = n
        while i < n:
            j = s.find("\n", i)
            line_end = n if j < 0 else j
            line = s[i:line_end]
            if (line.lstrip("\t") if strip else line) == delim:
                body_end = i
                i = n if j < 0 else j + 1
                break
            i = n if j < 0 else j + 1
        if not quoted:
            self.dq(start, [], None, body_end)     # $( ) and backticks in the body run
        rec["stdin"].append(s[start:body_end])
        return i

    def parse(self, i, term):
        s, n = self.s, self.n
        rec = {"words": [], "in": [], "stdin": [], "redirected": False}
        st = {"buf": [], "inword": False, "quoted": False, "redir": None, "here": None,
              "lead_q": False}
        pending = []
        paren = 0

        def endword():
            if not st["inword"]:
                return
            w = "".join(st["buf"])
            here = st["here"]
            if here == "string":
                rec["stdin"].append(w)
            elif here is not None:
                pending.append((rec, w, st["quoted"], here == "strip"))
            elif st["redir"] == "in":
                rec["in"].append(w)
            elif st["redir"] is None:
                # A quoted leading ~ is literal: `cat "~/x.py"` reads ./~/x.py.
                if st["lead_q"] and w.startswith("~"):
                    w = "./" + w
                rec["words"].append(w)
            st.update(buf=[], inword=False, quoted=False, redir=None, here=None, lead_q=False)

        def endcmd():
            nonlocal rec
            endword()
            if rec["words"] or rec["stdin"] or rec["in"]:
                self.items.append(("cmd", rec))
            rec = {"words": [], "in": [], "stdin": [], "redirected": False}

        def word(text, quoted=False):
            if not st["inword"] and quoted:
                st["lead_q"] = True
            st["buf"].append(text); st["inword"] = True
            if quoted:
                st["quoted"] = True

        def op(o):
            endcmd()
            self.items.append(("op", o))

        while i < n:
            c = s[i]
            if c == "\\":
                if i + 1 < n and s[i + 1] == "\n":
                    i += 2; continue
                word(s[i + 1] if i + 1 < n else "\\", True); i += 2; continue
            if c == "'":
                j = s.find("'", i + 1)
                if j < 0:
                    raise Unparseable()
                word(s[i + 1:j], True); i = j + 1; continue
            if c == "$" and s.startswith("$'", i):
                j, raw = i + 2, []
                while j < n and s[j] != "'":
                    if s[j] == "\\" and j + 1 < n:
                        raw.append(s[j:j + 2]); j += 2
                    else:
                        raw.append(s[j]); j += 1
                if j >= n:
                    raise Unparseable()
                try:
                    txt = codecs.decode("".join(raw), "unicode_escape")
                except Exception:
                    txt = DYN
                word(txt.replace(PATH_LIST, DYN), True); i = j + 1; continue
            if c == '"' or (c == "$" and s.startswith('$"', i)):
                if not st["inword"]:
                    st["lead_q"] = True
                i += 1 if c == '"' else 2
                st["inword"] = True; st["quoted"] = True
                i = self.dq(i, st["buf"], '"'); continue
            if c == "$" and s.startswith("$(", i):
                st["inword"] = True
                i = self.substitution(i + 2, st["buf"]); continue
            if c == "$":
                st["inword"] = True
                i = self.var(i, st["buf"]); continue
            if c == "`":
                st["inword"] = True
                i = self.backtick(i + 1, st["buf"]); continue
            if c in "<>" and i + 1 < n and s[i + 1] == "(":
                endword()
                i = self.sub(i + 2); word(DYN); continue
            if c == "#" and not st["inword"]:
                j = s.find("\n", i)
                i = n if j < 0 else j
                continue
            if c in " \t\r":
                endword(); i += 1; continue
            if c == "\n":
                endword(); i += 1
                for (r, delim, quoted, strip) in pending:
                    i = self.heredoc(i, r, delim, quoted, strip)
                pending.clear()
                op(";"); continue
            if c == "&" and s.startswith("&>", i):
                rec["redirected"] = True
                endword(); st["redir"] = "out"; i += 2
                if i < n and s[i] == ">":
                    i += 1
                continue
            if c in ";&|":
                j = i
                while j < n and s[j] in ";&|":
                    j += 1
                run = s[i:j]
                if "||" in run:
                    o = "||"
                elif "&&" in run:
                    o = "&&"
                elif "|" in run:
                    o = "|"
                elif run == "&":
                    o = "&"
                else:
                    o = ";"
                op(o); i = j; continue
            if c == "(":
                # `name()` / `name ()` is a function definition: its body runs only
                # when called, by a name the guard can't follow. Flag it.
                if s.startswith("()", i) or re.match(r"\(\s*\)", s[i:]):
                    self.funcdef = True
                op(";"); self.items.append(("open",)); paren += 1; i += 1; continue
            if c == ")":
                endcmd()
                if paren == 0:
                    if term == ")":
                        return i + 1
                    self.items.append(("close",))      # stray ')' (case pattern)
                    i += 1; continue
                self.items.append(("close",))
                paren -= 1; i += 1; continue
            if c in "<>":
                rec["redirected"] = True
                fd_in = c == "<"
                if st["inword"] and not st["quoted"] and "".join(st["buf"]).isdigit():
                    st.update(buf=[], inword=False)          # fd number: 2>&1
                else:
                    endword()
                if s.startswith("<<<", i):
                    st["here"] = "string"; i += 3; continue
                if s.startswith("<<", i):
                    i += 2
                    strip = i < n and s[i] == "-"
                    if strip:
                        i += 1
                    st["here"] = "strip" if strip else "doc"; continue
                j = i + 1
                while j < n and s[j] in ">|&":
                    j += 1
                if fd_in and s[i + 1:j].endswith("&"):
                    fd_in = False                            # <&3 duplicates an fd
                i = j
                st["redir"] = "in" if fd_in else "out"; continue
            word(c); i += 1
        if term is not None:
            raise Unparseable()
        endword()
        endcmd()
        return n


# ── State: possible working directories and literal variables ─────────────────
PATH_LIST = "\x03"                  # marker for a tracked path list
UNKNOWN_OLDPWD = DYN + "\x04"       # previous cwd cannot be inferred from the current cwd
RISKY = ("RISKY",)    # a variable that may hold a file name read from somewhere


class State:
    def __init__(self, cwds, vars_):
        self.cwds = set(cwds)          # "" = unknown
        self.vars = dict(vars_)        # name -> literal value, or None = unknown

    def copy(self):
        return State(self.cwds, self.vars)

    def change_directory(self, cwds):
        succ = self.copy()
        succ.cwds = cwds
        previous = next(iter(self.cwds)) if len(self.cwds) == 1 else ""
        succ.vars["OLDPWD"] = previous or None
        return succ

    def merge(self, other):
        out = State(self.cwds | other.cwds, {})
        for k in set(self.vars) | set(other.vars):
            a, b = self.vars.get(k, None), other.vars.get(k, None)
            if a is RISKY or b is RISKY:
                out.vars[k] = RISKY
            else:
                if a == b:
                    out.vars[k] = a
                elif any(isinstance(v, str) and v.startswith(PATH_LIST) for v in (a, b)):
                    out.vars[k] = RISKY
                else:
                    out.vars[k] = None
        return out


def expand(word, state, analyzer):
    """Replace \x01NAME\x02 by the variable's literal value, or DYN when unknown."""
    def rep(m):
        name = m.group(1)
        if name in state.vars:
            v = state.vars[name]
            if name == "OLDPWD" and (v is None or v is RISKY):
                return UNKNOWN_OLDPWD
            if v is RISKY:
                return DYN + ".py"         # may name source: judged as source
            return DYN if v is None else v
        if name == "HOME" and HOME:
            return HOME
        return DYN
    # bash expands ~ from $HOME, which the command itself may have reassigned.
    if (word == "~" or word.startswith("~/")) and "HOME" in state.vars:
        h = state.vars["HOME"]
        word = (DYN if (h is None or h is RISKY) else h) + word[1:]
    result = re.sub("\x01([A-Za-z_][A-Za-z0-9_]*)\x02", rep, word)
    if PATH_LIST in result and not re.fullmatch(r"\x03[0-9]+\x03", result):
        markers = re.findall(r"\x03[0-9]+\x03", result)
        if len(markers) == 1 and DYN not in result and markers[0] in analyzer.path_lists:
            marker = markers[0]
            paths, resolution, fallback = analyzer.path_lists[marker]
            return analyzer.path_list((result.replace(marker, p) for p in paths), state.cwds,
                                      result.replace(marker, fallback), resolution is None)
        result = re.sub(r"\x03[0-9]+\x03", DYN + ".py", result)
    return result


def brace_expand(word, cap=64):
    """bash brace expansion (`{cat,x.py}`, `a{b,c}d`), capped; a word without a
    comma inside braces is returned unchanged."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not m:
        return [word]
    out = []
    for alt in m.group(1).split(","):
        for w in brace_expand(word[:m.start()] + alt + word[m.end():], cap):
            out.append(w)
            if len(out) >= cap:
                return out
    return out


def cd_target(state, args, home_ok=True):
    """The set of cwds after `cd ARGS` succeeds."""
    phys = False
    rest = []
    for a in args:
        if not rest and a.startswith("-") and a not in ("-", "--") and len(a) > 1:
            phys = phys or "P" in a
            continue
        if not rest and a == "--":
            continue
        rest.append(a)
    if not rest:
        if "HOME" in state.vars:
            h = state.vars["HOME"]
            return {""} if (h is None or h is RISKY or not h.startswith("/")) else {posixpath.normpath(h)}
        return {HOME} if (HOME and home_ok) else {""}
    t = rest[0]
    if DYN in t or t == "-" or t.startswith("+"):
        return {""}
    if t == "~" or t.startswith("~/"):
        if not HOME:
            return {""}
        t = HOME + t[1:]
    elif t.startswith("~"):
        return {""}
    if phys and ".." in t.split("/"):
        return {""}
    if t.startswith("/"):
        return {posixpath.normpath(t)}
    if os.environ.get("CDPATH") or "CDPATH" in state.vars:
        return {""}                      # a relative cd may land anywhere on CDPATH
    out = set()
    for c in state.cwds:
        out.add("" if not c else posixpath.normpath(posixpath.join(c, t)))
    return out


# ── Per-tool option parsing → operands ────────────────────────────────────────
def short_cluster(tok, with_arg, words, k):
    """Walk a short-option cluster. Returns (letters, value, next_k): the letter whose
    value was consumed (attached or next word), or None."""
    letters = []
    for idx, ch in enumerate(tok[1:], start=1):
        if ch in with_arg:
            rest = tok[idx + 1:]
            if rest:
                return letters + [ch], (ch, rest), k + 1
            if k + 1 < len(words):
                return letters + [ch], (ch, words[k + 1]), k + 2
            return letters + [ch], (ch, ""), k + 1
        letters.append(ch)
    return letters, None, k + 1


def parse_grep(words):
    """-> dict(recursive, operands, pattern_files, includes)."""
    out = {"recursive": False, "operands": [], "pattern_files": [], "includes": []}
    pattern_given = False
    pos = []
    k = 0
    with_arg = "efABCmdD"
    long_arg = {"--regexp", "--file", "--after-context", "--before-context", "--context",
                "--max-count", "--directories", "--devices", "--include", "--exclude",
                "--exclude-dir", "--exclude-from", "--label", "--binary-files",
                "--group-separator"}
    while k < len(words):
        t = words[k]
        if t == "--":
            pos.extend(words[k + 1:]); break
        if t.startswith("--"):
            name, eq, val = t.partition("=")
            if name in long_arg and not eq:
                val = words[k + 1] if k + 1 < len(words) else ""
                k += 2
            else:
                k += 1
            if name in ("--recursive", "--dereference-recursive"):
                out["recursive"] = True
            elif name == "--directories" and val == "recurse":
                out["recursive"] = True
            elif name == "--regexp":
                pattern_given = True
            elif name == "--file":
                pattern_given = True; out["pattern_files"].append(val)
            elif name == "--include":
                out["includes"].append(val)
            continue
        if t.startswith("-") and len(t) > 1:
            letters, val, k = short_cluster(t, with_arg, words, k)
            if "r" in letters or "R" in letters:
                out["recursive"] = True
            if val:
                ch, v = val
                if ch == "e":
                    pattern_given = True
                elif ch == "f":
                    pattern_given = True; out["pattern_files"].append(v)
                elif ch == "d" and v == "recurse":
                    out["recursive"] = True
            continue
        pos.append(t); k += 1
    out["operands"] = pos if pattern_given else pos[1:]
    return out


def parse_sed(words):
    """-> (in_place, operands, script_files)."""
    pos, files, script_given, k = [], [], False, 0
    while k < len(words):
        t = words[k]
        if t == "--":
            pos.extend(words[k + 1:]); break
        if t.startswith("--"):
            name, eq, val = t.partition("=")
            if name == "--in-place":
                return True, [], []
            if name in ("--expression", "--file", "--line-length") and not eq:
                val = words[k + 1] if k + 1 < len(words) else ""
                k += 2
            else:
                k += 1
            if name == "--expression":
                script_given = True
            elif name == "--file":
                script_given = True; files.append(val)
            continue
        if t.startswith("-") and len(t) > 1:
            letters, val, k = short_cluster(t, "efl", words, k)
            if "i" in letters:
                return True, [], []
            if val and val[0] == "e":
                script_given = True
            elif val and val[0] == "f":
                script_given = True; files.append(val[1])
            continue
        pos.append(t); k += 1
    return False, (pos if script_given else pos[1:]), files


def parse_plain(words, with_arg="", long_arg=()):
    """cat/head/tail: every non-option word is a file."""
    pos, k = [], 0
    while k < len(words):
        t = words[k]
        if t == "--":
            pos.extend(words[k + 1:]); break
        if t.startswith("--"):
            name, eq, _ = t.partition("=")
            k += 2 if (name in long_arg and not eq) else 1
            continue
        if t.startswith("-") and len(t) > 1:
            _, _, k = short_cluster(t, with_arg, words, k)
            continue
        pos.append(t); k += 1
    return [p for p in pos if p != "-"]


def parse_rg(words, tool):
    """-> (paths, globs, files_mode, pattern_files)."""
    pattern_given, files_mode = False, False
    pos, globs, pfiles, k = [], [], [], 0
    val_opts = {"-t", "-T", "--type", "--type-not", "-A", "-B", "-C", "-m", "--max-count",
                "-j", "--threads", "-M", "--max-columns", "--max-depth", "-d", "--depth",
                "--ignore-file", "--pre", "-E", "--encoding", "--sort", "--sortr",
                "--context", "--after-context", "--before-context", "-r", "--replace"}
    if tool != "rg":
        val_opts -= {"-r", "--replace", "-d"}
    while k < len(words):
        t = words[k]
        if t == "--":
            pos.extend(words[k + 1:]); break
        nxt = words[k + 1] if k + 1 < len(words) else ""
        if t in ("-g", "--glob", "--iglob", "-G"):
            globs.append(nxt); k += 2; continue
        if t.startswith(("--glob=", "--iglob=")):
            globs.append(t.split("=", 1)[1]); k += 1; continue
        if t in ("-e", "--regexp"):
            pattern_given = True; k += 2; continue
        if t in ("-f", "--file"):
            pattern_given = True; pfiles.append(nxt); k += 2; continue
        if t.startswith(("--regexp=",)):
            pattern_given = True; k += 1; continue
        if t.startswith("--file="):
            pattern_given = True; pfiles.append(t.split("=", 1)[1]); k += 1; continue
        if t == "--files":
            files_mode = True; k += 1; continue
        if t in val_opts:
            k += 2; continue
        if t.startswith("-") and len(t) > 1:
            k += 1; continue
        pos.append(t); k += 1
    paths = pos if (pattern_given or files_mode) else pos[1:]
    return paths, globs, pfiles


# ── Small reads (2026-12-21) ──────────────────────────────────────────────────
LINE_BYTES = 80
MATCH_LINES = 40                    # what a search of one named file is taken to print


def read_estimate(tool, args):
    """Bytes the tool will print PER FILE, as a string; "" = the whole file. The caller
    caps it at the file's size. A guess for searches, close for line ranges. An option
    this doesn't read (a unit suffix, an odd sed address) means the whole file."""
    num = r"([0-9]{1,9})"
    lines = None
    if tool in ("head", "tail"):
        total, k = 10 * LINE_BYTES, 0
        while k < len(args):
            a = args[k]; k += 1
            if a in ("-n", "-c", "--lines", "--bytes"):
                a = ("-c" if a in ("-c", "--bytes") else "-n") + (args[k] if k < len(args) else ""); k += 1
            a = re.sub(r"^--(line|byte)s=", lambda m: "-n" if m[1] == "line" else "-c", a)
            m = re.match(r"-([nc]?)([+-]?[0-9].*)$", a)
            if not m:
                continue
            # `tail -n +5` and `head -n -5` print most of the file; `tail -n -5` is five lines.
            v = re.fullmatch((r"-?" if tool == "tail" else "") + num, m[2])
            if not v:
                return ""
            total = int(v[1]) * (1 if m[1] == "c" else LINE_BYTES)
        return str(total)
    if tool == "sed":
        if not any(re.fullmatch(r"-[A-Za-z]*n[A-Za-z]*|--quiet|--silent", a) for a in args):
            return ""
        lines = 0
        words = [a for a in args if not re.fullmatch(r"-[A-Za-z]+|--quiet|--silent", a)]
        given = [b for a, b in zip(args, args[1:]) if re.fullmatch(r"-[A-Za-z]*e", a)]
        for part in re.split(r"[;\n]", ";".join(given or words[:1])):
            m = re.fullmatch(r"\s*" + num + r"(?:,(\+?)" + num + r")?\s*p\s*", part)
            if m:
                a, b = int(m[1]), int(m[3] or m[1])
                lines += b + 1 if m[2] else max(1, b - a + 1)
            elif re.fullmatch(r"\s*\$p\s*|\s*=\s*", part):
                lines += 1
            elif re.fullmatch(r"\s*/.*/I?(,(/.*/I?|\+?[0-9]{1,3}))?\s*p\s*", part):
                lines += MATCH_LINES
            elif part.strip():
                return ""
    elif tool in ("grep", "egrep", "fgrep", "rg", "ag", "ack"):
        lines, context, k = MATCH_LINES, 0, 0
        while k < len(args):
            a = args[k]; k += 1
            if a in ("-e", "-f", "--regexp", "--file"):
                k += 1; continue                 # its value is a pattern, not an option
            if a == "--":
                break
            if a in ("--count", "--files-with-matches", "--files-without-match", "--quiet") or \
                    re.fullmatch(r"-[A-Za-z]*[clLq][A-Za-z]*", a):
                return str(LINE_BYTES)
            m = re.fullmatch(r"-[A-Za-z]*([ABCm])([0-9]*)", a) or re.fullmatch(r"-()([0-9]+)", a) or \
                re.fullmatch(r"--(after-context|before-context|context|max-count)(?:=([0-9]+))?", a)
            if not m:
                continue
            v = m[2]
            if not v:
                v = args[k] if k < len(args) else ""; k += 1
            if not re.fullmatch(num, v):
                return ""
            if m[1] in ("m", "max-count"):
                lines = int(v)                   # asking for 2,000 matches means expecting them
            else:
                context += int(v) * (1 if m[1] in ("A", "B", "after-context", "before-context") else 2)
        lines *= 1 + context
    return "" if lines is None else str(lines * LINE_BYTES)


MEASURE = os.environ.get("GG_MEASURE") == "1"
MEASURE_CAP = 200000                # more than any limit worth setting; reading stops there
# On some machines grep is ugrep, whose --save-config writes a file and whose --pager and
# --filter start programs. So a search is run only when every option is one of these.
PLAIN_GREP = re.compile(r"-[nHhiwxclLoEFPvsqab]*([ABCm][0-9]*|e.*)?|-[0-9]+|--(count|ignore-case|line-number|"
                        r"fixed-strings|extended-regexp|only-matching|word-regexp|invert-match|no-filename|"
                        r"with-filename|(after-|before-)?context(=[0-9]+)?|max-count(=[0-9]+)?|regexp(=.*)?)?", re.S)
measured = 0


def grep_output(tool, args, cwds):
    """Bytes this exact search prints, as "=BYTES:KEY", or None when it can't be measured.
    KEY names the search: its bytes cover all its files, so they count once. Only grep
    with PLAIN_GREP options, and only over ordinary files."""
    global measured
    if tool not in ("grep", "egrep", "fgrep") or measured >= 20 or len(cwds) != 1:
        return None
    cwd = next(iter(cwds))
    if not cwd.startswith("/") or any(DYN in a or VO in a or "\0" in a for a in args):
        return None
    import glob
    # Sort the words into options, the pattern, and the files, which bash expands and we must too.
    argv, files, k, pattern_seen = [], [], 0, False
    while k < len(args):
        a = args[k]; k += 1
        if a.startswith("-") and a != "-":
            if not PLAIN_GREP.fullmatch(a):
                return None
            argv.append(a)
            if a == "--":
                files += args[k:]; break
            pattern_seen |= bool(re.match(r"-[A-Za-z]*e|--regexp", a))
            if re.fullmatch(r"-[A-Za-z]*[ABCme]|--(regexp|max-count|(after-|before-)?context)", a) and k < len(args):
                argv.append(args[k]); k += 1         # the option's value
        else:
            files.append(a)
    if not pattern_seen:
        argv += ["-e", files.pop(0)] if files else []
    argv = [a for a in argv if a != "--"] + ["--"]
    for a in files:
        if "{" in a:
            return None
        path = os.path.join(cwd, HOME + a[1:] if a.startswith("~/") and HOME else a)
        found = sorted(glob.glob(path)) if re.search(r"[*?[]", a) else [path]
        for f in found:
            if os.path.exists(f) and not os.path.isfile(f):
                return None                          # a pipe or a device could hang or never end
            # The name is printed with each match, so keep it as short as the command has it.
            argv.append(os.path.relpath(f, cwd) if not a.startswith(("/", "~")) else f)
    if argv[-1] == "--":
        return None                                  # reads standard input, or no file matched
    import subprocess
    measured += 1
    try:
        run = subprocess.Popen(["timeout", "1", "grep", *({"egrep": ["-E"], "fgrep": ["-F"]}.get(tool, [])), *argv],
                               cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        with run.stdout:
            size = len(run.stdout.read(MEASURE_CAP))
        rc = run.wait()
        if rc == 124:
            measured = 20                            # too slow: measure nothing more
    except (OSError, ValueError):
        return None
    # 1 is "no match"; 2 is a missing file or a bad pattern, which print nothing when bash runs it either.
    return f"={size}:{measured}" if rc in (0, 1, 2) and size < MEASURE_CAP else None


# ── Wrappers ──────────────────────────────────────────────────────────────────
def unwrap(words, cmd_cwds):
    """Strip command-position wrappers. Returns (words, flags, cwds) where flags may
    hold 'xargs', and cwds is overridden by env -C / sudo -D."""
    flags = set()
    cwds = cmd_cwds
    k = 0
    for _ in range(16):
        if k >= len(words):
            break
        w = base(words[k])
        if ASSIGN.match(words[k]):
            k += 1; continue
        if w in ("sudo", "doas"):
            k += 1
            while k < len(words) and words[k].startswith("-"):
                o = words[k]; k += 1
                if o in ("-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U", "-T", "-D", "--chdir",
                         "--user", "--group", "--host", "--prompt"):
                    if o in ("-D", "--chdir") and k < len(words):
                        cwds = {"" if DYN in words[k] else words[k]} if words[k].startswith("/") else {""}
                    k += 1
            continue
        if w == "command":
            if k + 1 < len(words) and words[k + 1] in ("-v", "-V"):
                return [], flags, cwds
            k += 1
            while k < len(words) and words[k] == "-p":
                k += 1
            continue
        if w == "watch":
            k += 1
            while k < len(words) and words[k].startswith("-"):
                o = words[k]; k += 1
                if o in ("-n", "--interval", "-d", "-q", "--equexit"):
                    if o in ("-n", "--interval", "-q", "--equexit"):
                        k += 1
            continue
        if w in ("builtin", "nohup", "exec", "time"):
            k += 1
            while k < len(words) and words[k].startswith("-"):
                o = words[k]; k += 1
                if w == "exec" and o == "-a":
                    k += 1
            continue
        if w == "nice":
            k += 1
            while k < len(words) and words[k].startswith("-"):
                o = words[k]; k += 1
                if o in ("-n", "--adjustment"):
                    k += 1
            continue
        if w in ("ionice", "chrt", "taskset", "stdbuf"):
            k += 1
            while k < len(words) and words[k].startswith("-"):
                o = words[k]; k += 1
                if len(o) == 2 and o[1] in "cnpioe":
                    k += 1
            if w in ("chrt", "taskset") and k < len(words):
                k += 1
            continue
        if w == "timeout":
            k += 1
            while k < len(words) and words[k].startswith("-"):
                o = words[k]; k += 1
                if o in ("-s", "--signal", "-k", "--kill-after"):
                    k += 1
            k += 1                                    # DURATION
            continue
        if w == "env":
            k += 1
            while k < len(words):
                o = words[k]
                if o in ("-i", "-0", "--ignore-environment", "--null", "-v", "--debug"):
                    k += 1
                elif o in ("-u", "--unset"):
                    k += 2
                elif o in ("-C", "--chdir") or o.startswith("--chdir="):
                    d = o.split("=", 1)[1] if "=" in o else (words[k + 1] if k + 1 < len(words) else "")
                    k += 1 if "=" in o else 2
                    cwds = {posixpath.normpath(d)} if (d.startswith("/") and DYN not in d) else {""}
                elif o in ("-S", "--split-string") or o.startswith("--split-string="):
                    return None, flags, cwds          # caller: re-lex unknown → loose
                elif ASSIGN.match(o):
                    k += 1
                else:
                    break
            continue
        if w == "xargs":
            flags.add("xargs")
            k += 1
            while k < len(words) and words[k].startswith("-"):
                o = words[k]; k += 1
                if o in ("-I", "-n", "-L", "-P", "-s", "-d", "-E", "-a", "--arg-file",
                         "--max-args", "--max-procs", "--delimiter", "--max-chars"):
                    if o in ("-a", "--arg-file") and k < len(words):
                        flags.add("argfile:" + words[k])
                    k += 1
            continue
        break
    return words[k:], flags, cwds


# ── Analysis ──────────────────────────────────────────────────────────────────
# Bound filesystem work and keep unsupported shell expansions on the old path.
GLOB_LIST_CAP = 10000
FIND_LIST_CAP = 2000
PLAIN_PATH = re.compile(r"[/A-Za-z0-9_.+@%:,=*?\[\]-]+")


def literal_paths(words, cwds):
    """Include the literal spelling (quoted or unmatched) and glob matches."""
    import glob
    from itertools import islice

    paths = set()
    for word in words:
        if not PLAIN_PATH.fullmatch(word) or word.startswith("-"):
            return None
        paths.add(word)
        if not glob.has_magic(word):
            continue
        # Include dotfiles because dotglob may be enabled in the user's shell.
        if sys.version_info < (3, 11) or "[[" in word or "**" in word:
            return None
        for cwd in ("",) if word.startswith("/") else cwds:
            if not cwd and not word.startswith("/"):
                return None
            prefix = cwd.rstrip("/") + "/" if cwd else ""
            for match in islice(glob.iglob(glob.escape(prefix) + word, include_hidden=True), GLOB_LIST_CAP + 1):
                path = match[len(prefix):]
                if not PLAIN_PATH.fullmatch(path) or any(c in path for c in "*?["):
                    return None
                paths.add(path)
                if len(paths) > GLOB_LIST_CAP:
                    return None
    return paths


def names_prose_only(pattern):
    """`*.md`: ends in a prose or data extension. `*.sql`, `*`, `*.*`, `*.[mp]*`, `*.md*` and `*.{md,py}` don't count."""
    return bool(PROSE_EXT.search(pattern) and not SRC_EXT.search(pattern))


def is_prose_glob(word, cwds):
    """Named like prose, and it matches something: each match is then judged on its own, links resolved."""
    return names_prose_only(word) and len(literal_paths([word], cwds) or ()) > 1


def outside_paths(paths, cwds, recursive=False):
    """Return None if a spelling cannot be resolved in the reader's context."""
    if not paths or not REPO_ROOTS:
        return None
    outside = True
    for path in paths:
        for cwd in ("",) if path.startswith("/") else cwds:
            if not cwd and not path.startswith("/"):
                return None
            absolute = posixpath.join(cwd, path)
            component = "/"
            for part in absolute.split("/"):
                if not part or part == ".":
                    continue
                component = posixpath.join(component, part)
                if posixpath.normpath(component) == "/proc" or os.path.islink(component):
                    return None
            try:
                resolved = os.path.realpath(absolute, strict=True)
            except OSError:
                return None
            for spelling in (absolute, resolved):
                if any(spelling == root or spelling.startswith(root + "/")
                       or (recursive and root.startswith(spelling.rstrip("/") + "/"))
                       for root in REPO_ROOTS):
                    outside = False
    return outside


def find_paths(words, cwds):
    """Trace a plain find with literal roots and read-only predicates."""
    starts = []
    i = 2 if words[1:2] == ["-P"] else 1
    while i < len(words) and not words[i].startswith("-") and PLAIN_PATH.fullmatch(words[i]):
        if any(c in words[i] for c in "*?["):
            return None
        starts.append(words[i])
        i += 1
    if not starts:
        return None
    maxdepth = FIND_LIST_CAP
    name = filetype = None
    while i < len(words):
        flag = words[i]
        i += 1
        if flag == "-print" and i == len(words):
            break
        if i == len(words):
            return None
        value = words[i]
        i += 1
        if flag == "-maxdepth" and value.isascii() and value.isdecimal() and len(value) < 10:
            maxdepth = int(value)
        elif flag == "-type" and value in ("f", "d", "l") and filetype is None:
            filetype = value
        elif flag == "-name" and PLAIN_PATH.fullmatch(value) and "[[" not in value and name is None:
            name = value
        else:
            return None

    pending = []
    for start in starts:
        for cwd in ("",) if start.startswith("/") else cwds:
            if not cwd and not start.startswith("/"):
                return None
            prefix = cwd.rstrip("/") + "/" if cwd else ""
            pending.append((prefix + start, prefix, 0))
    paths = []
    visited = 0
    try:
        while pending:
            path, prefix, depth = pending.pop()
            visited += 1
            if visited > FIND_LIST_CAP:
                return None
            link = os.path.islink(path)
            if not link and not os.path.exists(path):
                continue
            directory = not link and os.path.isdir(path)
            type_matches = (filetype is None or (filetype == "l" and link)
                            or (filetype == "d" and directory)
                            or (filetype == "f" and not link and os.path.isfile(path)))
            if type_matches and (name is None or fnmatch.fnmatchcase(posixpath.basename(path.rstrip("/")), name)):
                # Output used by a shell word list can undergo field splitting and globbing.
                result = path[len(prefix):]
                if not PLAIN_PATH.fullmatch(result) or any(c in result for c in "*?["):
                    return None
                paths.append(result)
            if directory and depth < maxdepth:
                with os.scandir(path) as entries:
                    for entry in entries:
                        pending.append((entry.path, prefix, depth + 1))
                        if visited + len(pending) > FIND_LIST_CAP:
                            return None
    except OSError:
        return None
    return paths


class Analyzer:
    def __init__(self):
        self.records = []
        self.text_all = cmd
        self.path_lists = {}
        self.est = ""                  # read_estimate() of the tool being judged

    def path_list(self, paths, cwds, fallback, unresolved=False):
        paths = set(paths)
        marker = PATH_LIST + str(len(self.path_lists)) + PATH_LIST
        resolution = None if unresolved else outside_paths(paths, cwds)
        self.path_lists[marker] = (paths, resolution, fallback)
        return marker

    def output_paths(self, rec, cur, lines=False):
        if not rec or rec["redirected"] or not rec["words"]:
            return None
        words = [expand(word, cur, self) for word in rec["words"]]
        if words[0] == "find":
            return find_paths(words, cur.cwds)
        if words[0] == "echo" and not lines:
            paths = words[1:]
        elif words[:2] in (["printf", r"%s\n"], ["printf", "%s\n"]):
            paths = words[2:]
        else:
            return None
        if all(PLAIN_PATH.fullmatch(path) and not path.startswith("-")
               and not any(c in path for c in "*?[") for path in paths):
            return paths
        return None

    def emit(self, kind, cwds, path=None):
        if kind == "D":
            self.records.append(("D", "", path or "deny"))
            return
        if path is not None:
            if path in self.path_lists:
                paths, outside_at_binding, fallback = self.path_lists[path]
                outside_at_read = outside_paths(paths, cwds, kind == "R")
                if outside_at_binding is None or outside_at_read is None:
                    self.emit(kind, cwds, fallback)
                if not outside_at_binding or not outside_at_read:
                    # Keep checking known paths for reads that reach repo source.
                    for concrete in sorted(paths):
                        self.emit(kind, cwds, concrete)
                return
            if "\n" in path or "\x1f" in path or VO in path:
                self.records.append(("D", "", "unrepresentable path"))
                return
            if DYN in path:
                if UNKNOWN_OLDPWD in path:
                    if kind != "F" or SRC_EXT.search(path):
                        self.records.append(("D", "", "unknown OLDPWD"))
                    return
                # Unknown at guard time. A source extension, or a recursive walk of an
                # unknown place, is judged by the literal directory it starts in (P):
                # under a dir that is outside the repo and holds no repo, it can't read
                # repo source (`~/.claude/hooks/x/$f`, `$f` after `cd /tmp/…`). With no
                # known starting dir, or a `..` after the unknown part, deny.
                if kind != "F" or SRC_EXT.search(path.replace(DYN, "")):
                    head, tail = path.split(DYN, 1)
                    pdir = head if (head == "" or head.endswith("/")) else posixpath.dirname(head)
                    if pdir == "~" or pdir.startswith("~/"):
                        pdir = (HOME + pdir[1:]) if HOME else ""
                    if ".." in re.split(r"[/\x00]", tail):
                        self.records.append(("D", "", "dynamic path"))
                    elif pdir.startswith("/"):
                        self.records.append(("P", "", pdir))
                    elif pdir.startswith("~") or not cwds or "" in cwds:
                        self.records.append(("D", "", "dynamic path"))
                    else:
                        for c in sorted(cwds):
                            self.records.append(("P", c, pdir or "."))
                return
            # Gitignored source isn't indexed, so allow it. Only a source-named operand
            # pays for the git call; skipping it can only keep a deny, never add an allow.
            if (kind == "F" and SRC_EXT.search(path) and not ALLOWED.search(path)
                    and is_gitignored_file(path, cwds)):
                return
            if path.startswith(("/", "~")):
                cwds = {""}
        for c in sorted(cwds):
            self.records.append((kind, c, "" if path is None else path, self.est))

    def judge_tool(self, tool, args, cwds, piped_in, flags, dynamic_tool):
        if "xargs" in flags:
            # The file list arrives on stdin (or an -a file): judge the cwd.
            for f in flags:
                if f.startswith("argfile:"):
                    self.emit("F", cwds, f.split(":", 1)[1])
            self.emit("C", cwds)
            return
        if dynamic_tool:
            # `$PY -m pytest tests/x.py` runs a module; no read tool takes a name after -m.
            if len(args) > 1 and args[0] == "-m" and re.fullmatch(r"[A-Za-z_][\w.]*", args[1]):
                return
            recursive = any(re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*|--recursive|--dereference-recursive", a)
                            for a in args)
            for a in args:
                if not a.startswith("-"):
                    self.emit("R" if recursive else "F", cwds, a)
            return
        if tool in ("grep", "egrep", "fgrep"):
            g = parse_grep(args)
            for f in g["pattern_files"]:
                self.emit("F", cwds, f)
            if g["recursive"]:
                if g["includes"] and all(ALLOWED.search(i) or names_prose_only(i) for i in g["includes"]):
                    return
                if not g["operands"]:
                    self.emit("C", cwds)
                for o in g["operands"]:
                    self.emit("R", cwds, o)
            else:
                for o in g["operands"]:
                    self.emit("F", cwds, o)
        elif tool == "sed":
            in_place, ops, files = parse_sed(args)
            if in_place:
                return
            for o in ops + files:
                self.emit("F", cwds, o)
        elif tool in CAT_LIKE:
            for o in parse_plain(args, "vbsw" if tool == "nl" else "",
                                 ("--line-range", "--language", "--style") if tool.startswith("bat") else ()):
                self.emit("F", cwds, o)
        elif tool in ("head", "tail"):
            for o in parse_plain(args, "nc" + ("s" if tool == "tail" else ""),
                                 ("--lines", "--bytes", "--sleep-interval", "--pid")):
                self.emit("F", cwds, o)
        elif tool in ("rg", "ag", "ack"):
            paths, globs, pfiles = parse_rg(args, tool)
            for f in pfiles:
                self.emit("F", cwds, f)
            if globs and all(ALLOWED.search(x) for x in globs):
                return
            if not paths:
                if not piped_in:
                    self.emit("C", cwds)
                return
            for p in paths:
                self.emit("R", cwds, p)

    def find_exec(self, words, cwds):
        """find PATHS … -exec TOOL … {} ; — TOOL reads what find walks."""
        starts = []
        k = 1
        while k < len(words) and not words[k].startswith(("-", "(", "!")):
            starts.append(words[k]); k += 1
        while k < len(words):
            if words[k] in ("-exec", "-execdir", "-ok", "-okdir"):
                j = k + 1
                sub = []
                while j < len(words) and words[j] not in (";", "+"):
                    sub.append(words[j]); j += 1
                if sub and base(sub[0]) in READ_TOOLS:
                    if not starts:
                        self.emit("C", cwds)
                    for s0 in starts:
                        self.emit("R", cwds, s0)
                k = j + 1
                continue
            k += 1

    def run(self, text, depth, state):
        lx = Lexer(text, depth)
        items = lx.run()
        # Keywords count only in command position, as the lexer saw them: "function" or
        # "alias" inside a quoted commit message or a heredoc body is data (2026-10-31
        # bench: 4 false hits on commit/PR text).
        lead = [it[1]["words"][0] for it in items if it[0] == "cmd" and it[1]["words"]]
        alias = any(w in ("alias", "shopt") for w in lead)
        func = lx.funcdef or "function" in lead
        if alias or func:
            # A function/alias runs code under a name the guard can't follow. Aliases, and
            # functions whose bodies can't be cut out, get the whole-text check. A body is
            # walked below like any command, so a literal source read inside it is judged
            # there; what the walk can't see is a source path handed in as a call argument
            # (`rd(){ cat "$1"; }; rd x.py`). Deny when a body reads and a call argument or
            # assignment names source (2026-10-31: `p(){ just lua "$1" | sed -n '$p'; }`
            # denied on `..c.moveTo` in Lua call text).
            reach = None if alias else function_parts(text)
            if reach is None:
                if loose(text):
                    self.emit("D", None, "function or alias wrapping a read")
            elif LOOSE_TOOL.search(re.sub(r"[\\\"'\n]", "", reach[0])) and \
                    any(SRC_PATH.search(w) for w in re.split(r"[\s\"'=]+", reach[1])):
                self.emit("D", None, "function or alias wrapping a read")
            state = State({""} | state.cwds, {k: None for k in state.vars})
        self.walk(items, depth, state, text, lx.substitutions)

    def walk(self, items, depth, state, text, substitutions):
        stack = []
        cur = state
        ctl = 0
        loop_vars = {}
        chain_or = False
        prev_op = None
        last = None          # (old_state, success_state, may_fail, definite, in_pipe)
        for idx, it in enumerate(items):
            kind = it[0]
            if kind == "open":
                stack.append((cur.copy(), ctl, chain_or, prev_op, loop_vars.copy()))
                chain_or = False; last = None; prev_op = None
                continue
            if kind == "close":
                if stack:
                    cur, ctl, chain_or, prev_op, loop_vars = stack.pop()
                else:
                    cur = State({""} | cur.cwds, {k: None for k in cur.vars})
                last = (cur.copy(), cur.copy(), False, True, False)
                continue
            if kind == "op":
                o = it[1]
                if last is not None:
                    old, succ, may_fail, definite, in_pipe = last
                    if in_pipe or o in ("|", "&"):
                        # A pipeline stage's effects stay in its subshell — but the
                        # stage may be `while read f; do …; done`, whose body shares
                        # it, including the tracked list for that loop variable.
                        cur = old.copy()
                        for k, v in succ.vars.items():
                            if v is RISKY:
                                cur.vars[k] = RISKY
                            elif k in loop_vars.get(ctl, ()) and v in self.path_lists:
                                cur.vars[k] = v
                    elif o == "&&" and not chain_or:
                        cur = succ
                    elif may_fail or not definite or o == "||":
                        # `x || y`: y runs only when x failed, so x's effects may not apply
                        cur = old.merge(succ)
                    else:
                        cur = succ
                if o == "||":
                    chain_or = True
                elif o in (";", "&"):
                    chain_or = False
                prev_op = o
                last = None
                continue
            rec = it[1]
            nxt = None
            for later in items[idx + 1:]:
                if later[0] == "op":
                    nxt = later[1]
                    break
                if later[0] in ("open", "close"):
                    break
            in_pipe = prev_op == "|" or nxt in ("|", "&")
            definite = ctl == 0 and prev_op not in ("&&", "||")
            old = cur.copy()
            producer = None
            if prev_op == "|" and idx >= 2 and items[idx - 2][0] == "cmd":
                producer = items[idx - 2][1]
            succ, may_fail = self.command(rec, depth, cur, prev_op == "|", text,
                                          substitutions, producer)
            words0 = [w for w in rec["words"]]
            if words0 and words0[0] in OPEN_KW:
                ctl += 1
                if words0[0] in ("for", "select"):
                    # Reaching the body implies this header ran, including after &&.
                    definite = True
                if words0[0] in ("for", "select", "while"):
                    loop_vars[ctl] = {k for k, v in succ.vars.items()
                                          if v in self.path_lists and v != old.vars.get(k)}
            if words0 and words0[0] in CLOSE_KW:
                for name in loop_vars.pop(ctl, ()):
                    old.vars[name] = RISKY
                    succ = succ.copy()
                    succ.vars[name] = RISKY
                ctl = max(0, ctl - 1)
            last = (old, succ, may_fail, definite, in_pipe)

    def command(self, rec, depth, cur, piped_in, text, substitutions, producer):
        """Judge one simple command; return (state if it succeeds, may_fail)."""
        raw = rec["words"]
        def expand_input(word):
            assignment = ASSIGN.fullmatch(word)
            value = assignment[2] if assignment else word
            if value in substitutions:
                producer_rec, quoted = substitutions[value]
                paths = self.output_paths(producer_rec, cur)
                if paths:
                    if (quoted or assignment) and len(paths) > 1:
                        value = DYN + ".py" if any(SRC_EXT.search(p) for p in paths) else DYN
                    else:
                        value = self.path_list(paths, cur.cwds, DYN)
                    return word[:assignment.start(2)] + value if assignment else value
                if paths is None and producer_rec["words"][:1] == ["find"]:
                    value = DYN + ".py"
                    return word[:assignment.start(2)] + value if assignment else value
            word = re.sub(r"\x00sub[0-9]+\x00", DYN, word)
            return expand(word, cur, self)

        # A literal list can prove where the read lands, even when the names
        # have source extensions or come from a glob.
        if len(raw) >= 2 and raw[0] in ("for", "select"):
            # Non-source literal names wholly inside the repo keep their previous
            # behavior (e.g. a loop over explicitly named Markdown files).
            succ = cur.copy()
            items = [expand_input(w) for w in raw[3:]] if raw[2:3] == ["in"] else [DYN]
            paths = set()
            literal = True
            unresolved = False
            for word in items:
                if word in self.path_lists:
                    tracked, resolution, _ = self.path_lists[word]
                    paths.update(tracked)
                    unresolved |= resolution is None
                elif (matches := literal_paths([word], cur.cwds)) is not None:
                    paths.update(matches)
                else:
                    literal = False
            risky = any(DYN in w or SRC_EXT.search(w) or re.search(r"[*?\[]", w) for w in items)
            tracked_items = any(w in self.path_lists for w in items)
            if not literal and paths:
                succ.vars[raw[1]] = RISKY
            elif paths and (risky or tracked_items or any(p.startswith("/") for p in paths)
                            or any(outside_paths([p], cur.cwds) for p in paths)
                            or any(os.path.islink(posixpath.join(c, p))
                                   for p in paths for c in cur.cwds)):
                old_risky = tracked_items or any(
                    DYN in w or SRC_EXT.search(w) or (re.search(r"[*?\[]", w) and not ALLOWED.search(w)
                                                      # 2026-12-26: `for f in docs/*.md` was refused
                                                      # although each match is judged below anyway.
                                                      and not is_prose_glob(w, cur.cwds))
                    for w in items
                )
                fallback = DYN + ".py" if old_risky else DYN
                succ.vars[raw[1]] = self.path_list(paths, cur.cwds, fallback, unresolved)
            else:
                succ.vars[raw[1]] = RISKY if risky or tracked_items else None
            return succ, False
        words = [x for w in raw for x in brace_expand(expand_input(w))]
        # Leading keywords (`if cat x.py; then`, `! grep …`, `{ cat x; }`).
        while words and (words[0] in SKIP_KW or words[0] in OPEN_KW or words[0] in CLOSE_KW):
            if words[0] == "case":
                words = []
                break
            words = words[1:]
        # `read NAME…` / mapfile: the names come from input the guard can't see.
        if words and base(words[0]) in ("read", "mapfile", "readarray"):
            succ = cur.copy()
            # Only the simple pipeline form binds a whole line to a single variable.
            if (len(words) >= 2 and raw[:-1] in (["while", "read"], ["while", "read", "-r"])
                    and not rec["redirected"]):
                paths = self.output_paths(producer, cur, lines=True)
                if paths and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", words[-1]):
                    succ.vars[words[-1]] = self.path_list(paths, cur.cwds, DYN + ".py")
                    return succ, False
            for w in words[1:]:
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", w):
                    succ.vars[w] = RISKY
            if not any(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", w) for w in words[1:]):
                succ.vars["REPLY"] = RISKY
            for f in rec["in"]:
                self.emit("F", cur.cwds, expand_input(f))
            return succ, False
        lead = words
        # Pure assignments: update literal variables.
        if words and all(ASSIGN.match(w) for w in words):
            succ = cur.copy()
            for w in words:
                name, val = ASSIGN.match(w).groups()
                succ.vars[name] = (RISKY if DYN + ".py" == val else None) if DYN in val else val
                if "+=" in w.split("=", 1)[0] + "=":
                    succ.vars[name] = None
            for f in rec["in"]:
                self.emit("F", cur.cwds, expand_input(f))
            return succ, False
        if words and base(words[0]) in ("export", "declare", "typeset", "local", "readonly"):
            succ = cur.copy()
            for w in words[1:]:
                m = ASSIGN.match(w)
                if m:
                    succ.vars[m.group(1)] = None if DYN in m.group(2) else m.group(2)
            return succ, False
        if words and base(words[0]) == "unset":
            succ = cur.copy()
            for w in words[1:]:
                if not w.startswith("-"):
                    succ.vars[w] = None
            return succ, False
        if words and base(words[0]) in ("cd", "pushd"):
            succ = cur.change_directory(cd_target(cur, words[1:]))
            # A cd into a directory that exists and can be entered now won't fail, so
            # `cd /tmp; grep -r .` reads /tmp, not the repo (2026-10-31 hook bench false hit).
            # Unknown targets ("") and missing dirs stay may-fail: fail closed.
            sure = all(c and os.path.isdir(c) and os.access(c, os.X_OK) for c in succ.cwds)
            return succ, not sure
        if words and base(words[0]) == "popd":
            return cur.change_directory({""}), True

        inner, flags, cwds = unwrap(words, cur.cwds)
        if inner is None:
            if loose(" ".join(words)):
                self.emit("D", None, "env -S")
            return cur, False
        if rec["in"]:
            judged = not inner or base(inner[0]) in READ_TOOLS or DYN in inner[0] \
                or base(inner[0]) in SHELLS or base(inner[0]) in ("while", "read", "mapfile", "readarray")
            if not inner and not lead:
                judged = True
            if judged:
                for f in rec["in"]:
                    self.emit("F", cwds, expand_input(f))
        if not inner:
            return cur, False
        w0 = inner[0]
        b0 = base(w0)
        dynamic_tool = w0 in self.path_lists
        args = inner[1:]
        if DYN in w0:
            # A run-time word in command position (`$(echo cat)`, `$X`, and the
            # word-splitting `cat${IFS}x.py`): unknown means "may be a read tool".
            parts = w0.split(DYN)
            static = w0.replace(DYN, "")
            if base(parts[0]) in READ_TOOLS:
                dynamic_tool = True
                args = [p for p in parts[1:] if p] + args
            elif not static or base(static) in READ_TOOLS:
                dynamic_tool = True
        if dynamic_tool or b0 in READ_TOOLS:
            self.est = "" if dynamic_tool else read_estimate(b0, args)
            if MEASURE and not dynamic_tool and not flags:
                self.est = grep_output(b0, args, cwds) or self.est
            self.judge_tool(b0, args, cwds, piped_in, flags, dynamic_tool)
            self.est = ""
        elif b0 == "find":
            self.find_exec(inner, cwds)
        elif b0 in SHELLS:
            sub_state = State(cwds, {})
            has_c = has_operand = False
            for k in range(1, len(inner)):
                if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", inner[k]):
                    has_c = True
                    if k + 1 < len(inner):
                        if DYN in inner[k + 1] and loose(text):
                            self.emit("D", None, "shell code built at run time")
                        self.run(inner[k + 1].replace(DYN, " "), depth + 1, sub_state)
                    break
                if not inner[k].startswith(("-", "+")):
                    has_operand = True
                    break
            if not has_c and not has_operand:
                for body in rec["stdin"]:
                    self.run(body, depth + 1, sub_state)
                if piped_in and loose(text):
                    self.emit("D", None, "read piped into a shell")
        elif b0 == "eval":
            code = " ".join(inner[1:])
            if DYN in code and loose(text):
                self.emit("D", None, "eval of code built at run time")
            self.run(code.replace(DYN, " "), depth + 1, State(cwds, cur.vars))
        elif b0 in ("source", ".") and len(inner) > 1 and (inner[1] in ("/dev/stdin", "-") or DYN in inner[1]):
            if loose(text):
                self.emit("D", None, "source of generated code")
        return cur, False


try:
    if PATH_LIST in cmd:
        sys.exit(2)
    if len(cmd) > 65536:
        sys.exit(3)
    a = Analyzer()
    a.run(cmd, 0, State({SESSION_CWD}, {}))
    seen = set()
    out = []
    for r in a.records:
        if r not in seen or r[0] in ("F", "R"):      # reading a file twice costs twice
            seen.add(r)
            out.append("\x1f".join(r))
    sys.stdout.write("\n".join(out) + ("\n" if out else ""))
    sys.exit(0)
except Unparseable:
    # Bash can't run it as written either, but our lexer may be the one that is
    # wrong: deny on a loose whole-text match, otherwise hand to the legacy scan.
    sys.exit(2 if loose(cmd) else 3)
except TooDeep:
    sys.exit(2)
except SystemExit:
    raise
except Exception:
    sys.exit(3)
PY

# Judge one analyzer record. CWD_REAL is set by the caller to the record's cwd.
# Each returns 0 when the read is repo source (deny).
judge_file() {
  local tok="$1" gm grc g probe rprobe is_src=0
  gm=$(glob_matches "$tok"); grc=$?
  if [[ $grc -eq 2 ]]; then
    probe=$(abs_of "$tok")
    [[ -z "$probe" ]] || in_repo "$probe"
    return
  fi
  if [[ -n "$gm" ]]; then
    while IFS= read -r g; do
      [[ -n "$g" ]] && reads_repo_source "$g" && return 0
    done <<< "$gm"
    return 1
  fi
  printf '%s' "$tok" | grep -qE "$SRC_EXT" && is_src=1
  probe=$(abs_of "$tok")
  if [[ $is_src -eq 0 && -n "$probe" ]]; then
    rprobe=$(resolve_path "$probe")
    printf '%s' "$rprobe" | grep -qE "$SRC_EXT" && in_repo "$rprobe" && is_src=1
  fi
  [[ $is_src -eq 1 ]] || return 1
  allowed_loc "$tok" && return 1
  [[ -z "$probe" ]] && return 0            # relative, cwd unknown: fail closed
  in_repo "$probe"                          # lands outside the repo → jcode can't help
}

judge_recursive() {
  local tok="$1" gm grc g probe
  allowed_loc "$tok" && return 1
  gm=$(glob_matches "$tok"); grc=$?
  if [[ $grc -eq 2 ]]; then
    probe=$(abs_of "$tok")
    [[ -z "$probe" ]] || in_repo "$probe" || is_repo_ancestor "$probe"
    return
  fi
  if [[ -n "$gm" ]]; then
    while IFS= read -r g; do
      [[ -n "$g" ]] && reads_repo_source "$g" recursive && return 0
    done <<< "$gm"
    return 1
  fi
  probe=$(abs_of "$tok")
  [[ -z "$probe" ]] && return 0
  if [[ -f "$(resolve_path "$probe")" ]]; then
    reads_repo_source "$probe" recursive
    return
  fi
  dir_has_no_source "$(resolve_path "$probe")" && return 1
  in_repo "$probe" || is_repo_ancestor "$probe"
}

judge_cwd() {
  [[ -z "$CWD_REAL" ]] && return 0
  in_repo "$CWD_REAL" || is_repo_ancestor "$CWD_REAL"
}

# P: a path whose tail is computed at run time, judged by the literal dir it starts in.
# Deny when that dir is in the repo or holds one; an allowed location, or a dir outside
# every repo, can't yield repo source.
judge_prefix() {
  local tok="$1" probe
  allowed_loc "$tok" && return 1
  probe=$(abs_of "$tok")
  [[ -z "$probe" ]] && return 0
  allowed_loc "$probe" && return 1
  in_repo "$probe" || is_repo_ancestor "$probe"
}

# A directory in the repo holding no source file (docs/specs of .md) can be searched
# without reading source. Bounded: past the cap, assume it holds source.
dir_has_no_source() {
  local d="$1" n
  [[ -d "$d" ]] || return 1
  is_repo_ancestor "$d" && return 1
  n=$(find "$d" -type f 2>/dev/null | head -n 2001 | grep -cE "$SRC_EXT")
  [[ $(find "$d" -type f 2>/dev/null | head -n 2001 | wc -l) -le 2000 && "$n" -eq 0 ]]
}

# A blocked call costs the session a whole extra step, which is worth it for a tree
# search or a big dump and not for `grep -n "def test" one_file.py` (2026-12-21: 275
# blocks in 15 days, 109 followed by jcodemunch within three calls). So named files may
# be read while the command's estimated output stays under SMALL_MAX bytes in total.
# $1 = operand, $2 = bytes per file from read_estimate(), empty = whole file, or
# "=BYTES:KEY" from grep_output(): bytes for the whole search, counted once. Anything
# that isn't an existing regular file, or can't be sized, is not a small read.
# GREP_GUARD_SMALL_READ=0 turns this off.
SMALL_MAX="${GREP_GUARD_SMALL_READ:-16000}"
[[ "$SMALL_MAX" =~ ^[0-9]{1,9}$ ]] || SMALL_MAX=0
SMALL_TOTAL=0
small_read() {
  local tok="$1" est="$2" gm f size files=()
  (( SMALL_MAX > 0 )) || return 1
  if [[ "$est" =~ ^=([0-9]{1,9}):([0-9]+)$ ]]; then
    [[ "$SMALL_SEEN" == *" ${BASH_REMATCH[2]} "* ]] || SMALL_TOTAL=$((SMALL_TOTAL + BASH_REMATCH[1]))
    SMALL_SEEN+=" ${BASH_REMATCH[2]} "
    (( SMALL_TOTAL <= SMALL_MAX ))
    return
  fi
  [[ -z "$est" || "$est" =~ ^[0-9]{1,15}$ ]] || return 1
  gm=$(glob_matches "$tok") || return 1
  [[ -n "$gm" ]] || gm=$(abs_of "$tok")
  [[ -n "$gm" ]] || return 1
  while IFS= read -r f; do
    [[ -z "$f" ]] && continue
    [[ -f "$f" && -r "$f" ]] || return 1
    files+=("$f")
  done <<< "$gm"
  # One wc for the lot; with several files it ends with a total line, which is skipped.
  size=$(wc -c -- "${files[@]}" 2>/dev/null |
    awk -v est="$est" -v n="${#files[@]}" 'NR <= n { s = $1 + 0; if (est != "" && est + 0 < s) s = est + 0; t += s }
      END { if (NR < n) exit 1; printf "%d", t }') || return 1
  [[ "$size" =~ ^[0-9]+$ ]] || return 1
  SMALL_TOTAL=$((SMALL_TOTAL + size))
  (( SMALL_TOTAL <= SMALL_MAX ))
}

deny=0
USE_LEGACY=1
if command -v python3 >/dev/null 2>&1; then
  # -S: skip site.py (~10 ms of a ~15 ms start; the analyzer is stdlib-only).
  # -E: ignore PYTHON* env vars, so PYTHONPATH/PYTHONSTARTUP can't swap in code.
  # read_estimate() guesses 40 lines per search. When that guess would refuse the command,
  # judge it again with the searches run and their output counted (2026-12-26: a grep that
  # printed 7 lines was refused as 22 KB). Commands the guess lets through cost nothing extra.
  SESSION_CWD_REAL="$CWD_REAL"
  for measure in 0 1; do
    deny=0; SMALL_TOTAL=0; SMALL_SEEN=""; USE_LEGACY=1
    RECORDS=$(printf '%s' "$CMD" | GG_MEASURE=$measure python3 -S -E -c "$GG_PROG" "$CWD_REAL" "${ROOTS[@]}" 2>/dev/null)
    prc=$?
    if [[ $prc -eq 2 ]]; then
      deny=1; USE_LEGACY=0
    elif [[ $prc -eq 0 ]]; then
      USE_LEGACY=0
      SESSION_CWD_REAL="$CWD_REAL"
      while IFS=$'\x1f' read -r r_kind r_cwd r_path r_est; do
        [[ -z "$r_kind" ]] && continue
        CWD_REAL="$r_cwd"
        case "$r_kind" in
          D) deny=1 ;;
          F) judge_file "$r_path" && ! small_read "$r_path" "$r_est" && deny=1 ;;
          R) judge_recursive "$r_path" && ! small_read "$r_path" "$r_est" && deny=1 ;;
          C) judge_cwd && deny=1 ;;
          P) judge_prefix "$r_path" && deny=1 ;;
          *) deny=1 ;;                         # unknown record: fail closed
        esac
        if [[ $deny -eq 1 ]]; then
          [[ -n "${GREP_GUARD_DEBUG:-}" ]] && echo "grep-guard: record=$r_kind cwd=$r_cwd path=$r_path" >&2
          break
        fi
      done <<< "$RECORDS"
      CWD_REAL="$SESSION_CWD_REAL"
    fi
    # A second pass that failed has measured nothing: the first one's refusal stands.
    if [[ $measure -eq 1 && $USE_LEGACY -eq 1 ]]; then deny=1; USE_LEGACY=0; fi
    [[ $deny -eq 1 && $USE_LEGACY -eq 0 && $SMALL_MAX -gt 0 && "$CMD" == *grep* ]] || break
  done
fi

if [[ $USE_LEGACY -eq 1 ]]; then
# ── Legacy scan: used only when the analyzer is unavailable (no python3) or could
# not lex the command. Unchanged since 2026-10-22; errs toward denying source.

# A heredoc means the command is WRITING (e.g. `cat >> audit.md <<'EOF'`) — allow outright.
echo "$CMD" | grep -qE '<<' && exit 0

# Strip a trailing shell comment so an allowed path named in a comment cannot exempt a
# real source grep (the old whole-command substring-exception bug).
CMD_CLEAN=$(printf '%s' "$CMD" | sed -E 's/[[:space:]]+#.*$//')

# Split into command segments on  &&  ||  |  ;  &  (and newlines already split rows).
SEGMENTS=$(printf '%s' "$CMD_CLEAN" | sed -E 's/(&&|\|\||;|&|\|)/\n/g')

# rg/ag/ack are recursive-by-default: a segment whose command IS one of them and that has
# no allowed-location reference reads the source tree. (When piped into — `ps | rg foo` —
# the split puts rg first-word in its own segment with no path; we still allow that because
# such a segment has neither an explicit non-allowed path nor a recursive filesystem intent
# we can confirm. Explicit `rg foo scripts/` is caught by the per-segment path scan below.)
deny=0

while IFS= read -r seg; do
  [[ -z "${seg// /}" ]] && continue

  set -f; set -- $seg; set +f
  cmd0="${1:-}"
  base="${cmd0##*/}"            # /usr/bin/grep -> grep

  case "$base" in
    grep|egrep|fgrep|cat|head|tail|sed) ;;   # rg/ag/ack handled at whole-command level below
    *) continue ;;             # this segment's command is not a read tool → ignore its args
  esac

  # sed -i / --in-place is an EDIT (write), not a read.
  if [[ "$base" == sed ]] && echo "$seg" | grep -qE 'sed[[:space:]]+(-[a-zA-Z]*i|--in-place)'; then
    continue
  fi

  # Recursive grep: an actual -r/-R flag TOKEN reads a directory tree. Flag detection is
  # per-token, not whole-segment: hyphenated words in patterns or paths ("-MORTEM",
  # "/…/-opt-proj-…/MEMORY.md", "ytd-angel-pr-pin") are NOT flags.
  if [[ "$base" == grep || "$base" == egrep || "$base" == fgrep ]]; then
    recursive=0
    set -f
    for tok in $seg; do
      case "$tok" in
        --recursive|--dereference-recursive) recursive=1; break ;;
        --*) ;;                                            # long option, not recursive
        -*[rR]*) echo "$tok" | grep -qE '^-[a-zA-Z]+$' && { recursive=1; break; } ;;
      esac
    done
    set +f
    if [[ $recursive -eq 1 ]]; then
      # Deny only when a path operand can reach the repo tree. Walk the operands:
      # skip the command, flag tokens, redirects, detached numeric flag values, and
      # the first non-flag arg (the search pattern). Absolute/~ paths OUTSIDE the
      # repo are allowed (jcode can't help there); relative paths resolve in the
      # repo cwd and no-path means cwd itself → deny both.
      # Allowed locations are judged PER OPERAND (allowed_loc). The old whole-segment
      # ALLOWED_RE test let `grep -rn foo scripts/ /tmp/` through on the /tmp/ alone.
      # Exception: every --include filter naming an allowed kind (`--include=*.log`) or a
      # prose or data extension (`--include=*.md`, names_prose_only() above)
      # means only those files are read, whatever the tree.
      first=1; pattern_seen=0; has_path=0; repo_path=0; inc_any=0; inc_bad=0
      set -f
      for tok in $seg; do
        if [[ $first -eq 1 ]]; then first=0; continue; fi
        case "$tok" in
          --include=*)
            inc_any=1
            inc="${tok#--include=}"; inc="${inc//[\"\']/}"
            printf '%s' "$inc" | grep -qE "$ALLOWED_RE" && continue
            printf '%s' "$inc" | grep -qE "$PROSE_EXT" &&
              ! printf '%s' "$inc" | grep -qE "$SRC_EXT" || inc_bad=1
            continue ;;
        esac
        [[ "$tok" == -* ]] && continue
        [[ "$tok" == *">"* ]] && continue
        if [[ $pattern_seen -eq 0 ]]; then pattern_seen=1; continue; fi
        # After the pattern slot is filled, a bare numeral is a detached flag
        # value (`-A 3`), not a path. Checked after pattern_seen so a numeric
        # PATTERN (`grep -rl 500 /home/...`) can't swallow the path operand.
        echo "$tok" | grep -qE '^[0-9]+$' && continue
        has_path=1
        allowed_loc "$tok" && continue
        # A glob is judged by what it matches; past the cap, fail closed in the repo.
        gm=$(glob_matches "$tok"); grc=$?
        if [[ $grc -eq 2 ]]; then
          probe=$(abs_of "$tok")
          if [[ -z "$probe" ]] || in_repo "$probe" || is_repo_ancestor "$probe"; then repo_path=1; fi
          continue
        fi
        if [[ -n "$gm" ]]; then
          while IFS= read -r g; do
            [[ -n "$g" ]] && reads_repo_source "$g" recursive && repo_path=1
          done <<< "$gm"
          continue
        fi
        # A plain file is read alone (-r only matters for directories), so judge it
        # like a non-recursive operand: denied only when it is repo source.
        probe=$(abs_of "$tok")
        if [[ -n "$probe" && -f "$(resolve_path "$probe")" ]]; then
          reads_repo_source "$probe" recursive && repo_path=1
          continue
        fi
        case "$tok" in
          /*|"~"|"~"/*)
            probe=$(abs_of "$tok")
            if in_repo "$probe" || is_repo_ancestor "$probe"; then repo_path=1; fi ;;
          *) repo_path=1 ;;
        esac
      done
      set +f
      [[ $inc_any -eq 1 && $inc_bad -eq 0 ]] && continue
      if [[ $has_path -eq 0 || $repo_path -eq 1 ]]; then deny=1; break; fi
      continue
    fi
  fi

  # Scan THIS segment's tokens for a source file being READ. Skip the command itself,
  # flag tokens (--include=*.sh is a filter, not a file), and — for pattern-taking tools
  # (grep family, sed) — the first non-flag argument, which is the pattern/script text
  # ("ytd\.sh", 's/foo.py/bar/'), not a file operand.
  pattern_pending=0
  case "$base" in grep|egrep|fgrep|sed) pattern_pending=1 ;; esac
  set -f; prev=""; first=1
  for tok in $seg; do
    if [[ $first -eq 1 ]]; then first=0; prev="$tok"; continue; fi
    if [[ "$tok" == -* ]]; then prev="$tok"; continue; fi
    if [[ $pattern_pending -eq 1 && "$tok" != ">"* && "$prev" != ">" && "$prev" != ">>" ]]; then
      pattern_pending=0; prev="$tok"; continue
    fi
    # A glob operand reads every match: deny if any match is repo source (`cat
    # scripts/*` hid source behind an extensionless literal). Past the cap, fail
    # closed when the glob is in the repo. No match falls through to the literal rule.
    if [[ "$tok" != ">"* && "$prev" != ">" && "$prev" != ">>" ]]; then
      gm=$(glob_matches "$tok"); grc=$?
      if [[ $grc -eq 2 ]]; then
        probe=$(abs_of "$tok")
        if [[ -z "$probe" ]] || in_repo "$probe"; then deny=1; break; fi
        prev="$tok"; continue
      fi
      if [[ -n "$gm" ]]; then
        while IFS= read -r g; do
          [[ -n "$g" ]] && reads_repo_source "$g" && deny=1
        done <<< "$gm"
        [[ $deny -eq 1 ]] && break
        prev="$tok"; continue
      fi
    fi
    # A token is source when its literal spelling has a source extension, OR when it
    # resolves (symlink) into the repo onto a file that has one — `cat /tmp/notes.txt`
    # where notes.txt -> <repo>/scripts/x.py is a source read.
    is_src=0
    printf '%s' "$tok" | grep -qE "$SRC_EXT" && is_src=1
    if [[ $is_src -eq 0 && "$tok" != ">"* && "$prev" != ">" && "$prev" != ">>" ]]; then
      probe=$(abs_of "$tok")
      if [[ -n "$probe" ]]; then
        rprobe=$(resolve_path "$probe")
        printf '%s' "$rprobe" | grep -qE "$SRC_EXT" && in_repo "$rprobe" && is_src=1
      fi
    fi
    if [[ $is_src -eq 1 ]]; then
      [[ "$prev" == ">" || "$prev" == ">>" || "$tok" == ">"* ]] && { prev="$tok"; continue; }   # redirect target
      allowed_loc "$tok" && { prev="$tok"; continue; }                                            # allowed location
      # Source OUTSIDE the repo — jcode can't help there, so allow it. The guard sees the
      # RAW unexpanded command string, so a `~/…` operand never arrives as `/…`. Matching
      # only /* silently denied every home-dir source read (e.g. `grep -n foo
      # ~/.claude/hooks/discipline/grep-guard.sh`) while the identical /home/bill/…
      # spelling was allowed. Expand ~ to $HOME first, then apply the same containment
      # test to both spellings. in_repo() also resolves symlinks, so a home-dir link
      # into this repo is in-repo under either spelling. Relative operands stay denied.
      # The recursive branch above uses the same helpers — keep in sync.
      case "$tok" in
        /*|"~"|"~"/*) probe=$(abs_of "$tok")
                      ! in_repo "$probe" && { prev="$tok"; continue; } ;;                     # source outside repo
      esac
      deny=1; break
    fi
    prev="$tok"
  done
  set +f
  [[ $deny -eq 1 ]] && break
done <<< "$SEGMENTS"

# rg/ag/ack are recursive-by-default. Treat as a source search when invoked in command
# position EXCLUDING after a pipe (a piped `… | rg foo` reads stdin, not the tree) and
# with no allowed-location target.
# Operands are judged one by one with the same helpers as recursive grep: the old
# whole-command ALLOWED_RE test let `rg foo scripts/ /tmp/` and `rg foo /tmp/link`
# (link -> repo) through on the /tmp/ alone.
if [[ $deny -eq 0 ]] \
   && echo "$CMD_CLEAN" | grep -qE '(^|[;&(])[[:space:]]*(rg|ag|ack)\b'; then
  # Pipelines split on && || ; & — a single | is left inside, so stage 0 of each
  # pipeline is the command-position stage and later stages read stdin.
  PIPELINES=$(printf '%s' "$CMD_CLEAN" | sed -E 's/(&&|\|\||;|&)/\n/g')
  while IFS= read -r pl; do
    stage0="${pl%%|*}"
    stage0="${stage0#"${stage0%%[![:space:](]*}"}"     # strip leading space / (
    set -f; set -- $stage0; set +f
    case "${1##*/}" in rg|ag|ack) ;; *) continue ;; esac
    shift
    pattern_seen=0; has_path=0; repo_path=0; glob_any=0; glob_bad=0; want_val=""
    set -f
    for tok in "$@"; do
      if [[ -n "$want_val" ]]; then
        if [[ "$want_val" == glob ]]; then
          glob_any=1; printf '%s' "$tok" | grep -qE "$ALLOWED_RE" || glob_bad=1
        fi
        want_val=""; continue
      fi
      case "$tok" in
        -g|--glob|--iglob|-G) want_val=glob; continue ;;
        --glob=*|--iglob=*)
          glob_any=1; printf '%s' "${tok#*=}" | grep -qE "$ALLOWED_RE" || glob_bad=1; continue ;;
        -e|--regexp|-f|--file) pattern_seen=1; want_val=val; continue ;;   # pattern given by flag
        --regexp=*|--file=*) pattern_seen=1; continue ;;
        -t|-T|--type|--type-not|-A|-B|-C|-m|--max-count|-j|--threads|-M|--max-columns)
          want_val=val; continue ;;
        -*) continue ;;
        *">"*) continue ;;
      esac
      if [[ $pattern_seen -eq 0 ]]; then pattern_seen=1; continue; fi
      has_path=1
      allowed_loc "$tok" && continue
      case "$tok" in
        /*|"~"|"~"/*)
          probe=$(abs_of "$tok")
          if in_repo "$probe" || is_repo_ancestor "$probe"; then repo_path=1; fi ;;
        *) repo_path=1 ;;
      esac
    done
    set +f
    [[ $glob_any -eq 1 && $glob_bad -eq 0 ]] && continue
    if [[ $has_path -eq 0 || $repo_path -eq 1 ]]; then deny=1; break; fi
  done <<< "$PIPELINES"
fi
fi   # USE_LEGACY

# Tests assert WHICH path decided (a silent fall-back to the legacy scan would pass
# most cases and hide a broken analyzer).
[[ -n "${GREP_GUARD_DEBUG:-}" ]] && echo "grep-guard: path=$([[ $USE_LEGACY -eq 1 ]] && echo legacy || echo analyzer) deny=$deny" >&2

[[ $deny -eq 0 ]] && exit 0

# Collapse newlines/tabs BEFORE truncating: `head -c` cuts bytes, not lines, so a
# multi-line $CMD wrote N lines into the log and only the last carried `session=`.
# That silently broke one-entry-per-line parsing for the weekly review (385 of 3452
# lines were continuation junk). tr first, then truncate the now-single line.
log_entry "BLOCKED grep-guard cmd=$(printf '%s' "$CMD" | tr '\n\r\t' ' ' | head -c 120) session=$SESSION_ID"

REASON="Reading/searching repo source via shell is blocked for tree searches and for more than about $((SMALL_MAX / 1000)) KB of source per command — use jcodemunch (saves tokens, returns ranked structured results):

  • content/regex search  → mcp__jcodemunch__search_text(query=\"...\", repo=<repo>)
  • read a function/symbol → mcp__jcodemunch__get_symbol_source / get_context_bundle
  • read/outline a file    → mcp__jcodemunch__get_file_outline / get_file_content

Allowed without jcode: small reads of named files (grep -n, sed -n 10,60p, head), stdin
pipes (… | grep), logs/state/tmp/proc targets, non-source
files, gitignored files, source outside this repo, and writes (redirects/heredocs/sed -i).

Find the repo id with mcp__jcodemunch__list_repos(). Logged to state/hook-blocks.log"

emit_deny "$REASON"
