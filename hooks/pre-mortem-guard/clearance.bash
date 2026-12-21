# Sourced by edit-surface-guard.sh and surface-write-guard.sh: is this session's
# pre-mortem clearance valid? One copy, so the two guards can't disagree.
#
# The file is /tmp/premortem-cleared-<session id>, JSON {"ts": <epoch>, "status":
# "PRE-MORTEM-COMPLETE"}, written only by write-clearance-token.sh, good for two hours.
# FAIL CLOSED: anything unexpected returns 1, and clearance_error says why when the
# file is there but bad (the caller logs it).
CLEARANCE_PREFIX="/tmp/premortem-cleared"
CLEARANCE_MAX_AGE=7200

clearance_valid() {
  local session="${1:-}" file ts now
  clearance_error=""
  [[ -n "$session" && "$session" != */* ]] || return 1
  file="$CLEARANCE_PREFIX-$session"
  if [[ -L "$file" ]]; then clearance_error=symlink-at-token-path; return 1; fi
  [[ -f "$file" && -s "$file" ]] || return 1
  # Read on stdin: a Windows jq can't open an MSYS path such as /tmp/….
  # -s: the file must hold exactly one JSON document.
  ts=$(jq -rs 'if length == 1 then .[0] else error("not one document") end
               | select(.status == "PRE-MORTEM-COMPLETE") | .ts' < "$file" 2>/dev/null) || {
    clearance_error=token-parse-failed; return 1; }
  ts=${ts%$'\r'}                                  # a Windows jq ends lines with CRLF
  # ts must be a plain epoch integer: bash arithmetic EVALUATES its operands, so
  # "now" never expired and "a[$(cmd)]" ran a command (red-team 2026-10-23).
  [[ "$ts" =~ ^[0-9]{1,12}$ ]] || { clearance_error=token-ts-invalid; return 1; }
  now=$(date +%s) || return 1
  [[ "$now" =~ ^[0-9]+$ ]] || return 1
  (( 10#$ts <= now + 60 )) || { clearance_error=token-ts-future; return 1; }
  (( now - 10#$ts <= CLEARANCE_MAX_AGE )) || { rm -f "$file"; return 1; }
}
