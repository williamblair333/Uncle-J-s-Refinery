#!/usr/bin/env bash
# PreToolUse (Bash + publishing MCP tools) guard: keep anatomy-lab invention material from being
# published or uploaded by an agent: Anatomy's publish.mjs, claude.ai artifact/Docs publishing,
# Drive uploads, Gmail sends, scp/sftp/rsync/rclone to a remote, curl/wget/gh uploads of files
# under the guarded root (default /opt/proj/anatomy-lab; PUBLISH_GUARD_ROOTS). See publish_guard.py.
#
# QF Stage 3 (2026-12-05): public disclosure can destroy patentability, so there is NO override
# prefix: William publishes by hand after the filing decision. Blocks with exit 2.
# Like delete-guard.sh, this wrapper never FAILS OPEN: anything other than a clean 0 or 2 from
# the judge falls back to a regex run here in bash.
# Wired by install-reliability.sh; tests: tests/test_publish_guard.py.

DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
INPUT=$(cat)
ERRF=$(mktemp 2>/dev/null || echo "/tmp/publish-guard.$$")

printf '%s' "$INPUT" | python3 -I "$DIR/publish_guard.py" 2>"$ERRF"
RC=$?
MSG=$(cat "$ERRF" 2>/dev/null)
rm -f -- "$ERRF"

if [[ $RC -ne 0 && $RC -ne 2 ]]; then
    # Regex fallback: block when the call touches a guarded root (named in the input, or the
    # session's cwd is inside one) AND it looks like publishing or an upload.
    ROOTS="${PUBLISH_GUARD_ROOTS:-/opt/proj/anatomy-lab}"
    TOOL=$(printf '%s' "$INPUT" | jq -r '.tool_name // empty' 2>/dev/null)
    CWD=$(printf '%s' "$INPUT" | jq -r '.cwd // empty' 2>/dev/null)
    touches=0
    IFS=: read -r -a _roots <<< "$ROOTS"
    for _r in "${_roots[@]}"; do
        [[ -z "$_r" ]] && continue
        if [[ "$INPUT" == *"$_r"* || "$CWD" == "$_r" || "$CWD" == "$_r"/* ]]; then touches=1; fi
    done
    SENDY='publish\.mjs|(^|[^[:alnum:]_])(scp|sftp|rsync|rclone)[[:space:]]|curl[^|;&]*([[:space:]](-T|--upload-file|-F|--form)|(-d|--data[-a-z]*|--json)[[:space:]=]*["'"'"']?@)|--post-file|--body-file|gh[[:space:]]+(gist|release)|https?://'
    PUBLISH_TOOL='mcp__claude-artifacts__|mcp__claude_ai_(Claude_Docs__(create|batch|update)|Google_Drive__(create|update|copy|share)_file|Gmail__(send_message|create_draft|update_draft|reply|forward))'
    if [[ $touches -eq 1 ]] && { printf '%s' "$INPUT" | grep -qE -- "$SENDY" || [[ "$TOOL" =~ $PUBLISH_TOOL ]]; }; then
        MSG="BLOCKED (publish-guard, regex fallback: the judge exited $RC). This publishes or uploads from a guarded root (anatomy-lab invention material). There is no approval path for an agent: William publishes by hand after the filing decision."
        RC=2
    else
        exit 0
    fi
fi
[[ $RC -eq 0 ]] && exit 0

LOG="${PUBLISH_GUARD_LOG:-${UJ_HOOK_LOG:-$DIR/../../state/hook-blocks.log}}"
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

SESSION_ID=$(printf '%s' "$INPUT" | jq -r '.session_id // "unknown"' 2>/dev/null || echo unknown)
TOOL=$(printf '%s' "$INPUT" | jq -r '.tool_name // "?"' 2>/dev/null || echo "?")
CMD=$(printf '%s' "$INPUT" | jq -r '.tool_input.command // empty' 2>/dev/null)
SHORT=$(printf '%s' "${CMD:-$TOOL}" | tr '\n\r\t' ' ' | head -c 200)
NOW=$(date '+%Y-%m-%d %H:%M:%S')
hook_log_append "$LOG" "$NOW BLOCKED publish-guard cmd=$SHORT session=${SESSION_ID:-unknown}"
echo "$MSG" >&2
exit 2
