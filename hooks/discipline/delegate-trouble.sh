#!/usr/bin/env bash
# delegate-trouble.sh — make delegate failures get reported, and recoveries get announced.
#
# Two modes, both wired with `|| exit 0` so a broken script never blocks anything:
#   PostToolUse (mcp__delegate__.* | mcp__ask_local__.*), no argument:
#     a call that came back with an error is logged to state/delegate-trouble.jsonl, and the
#     session is told what to do: a backend failure gets reported to the Refinery session
#     (SendMessage) before falling back; a caller error (bad brief, refused path) gets fixed.
#   UserPromptSubmit, `--recovered`:
#     if this session logged a backend failure in the last 24 h and that backend has since
#     answered a call (state/delegate.jsonl ok:true), the session is told once that it's back,
#     so work moved off it goes back.
#
# Why: 2026-11-29 William: sessions hit trouble with agy, Codex or the local models and "just
# give up". They do the work themselves and nobody hears about it, so the cause never gets
# fixed: agy's login had been expired for a week, read as quota, and Heretic's container was
# gone. And when a backend came back, nobody told the sessions that had moved off it.
#
# The log keeps no prompt or result text: tool, kind, error code, a 200-char detail, project,
# session id. healthcheck.sh summarises the last 24 h at session start.
set -uo pipefail

PROJ_ROOTS="${UNCLE_J_PROJ_ROOT:+$UNCLE_J_PROJ_ROOT }/opt/proj /c/opt/proj"
LOG_ROOT=/opt/proj
for _cand in $PROJ_ROOTS; do
  [ -d "$_cand" ] && { LOG_ROOT="$_cand"; break; }
done
STATE="$LOG_ROOT/Uncle-J-s-Refinery/state"
LOG="$STATE/delegate-trouble.jsonl"
DELEGATE_LOG="${DELEGATE_LOG_FILE:-$STATE/delegate.jsonl}"
ASK_LOCAL_LOG="$STATE/ask_local.jsonl"

command -v jq >/dev/null 2>&1 || exit 0
INPUT=$(cat)
SESSION_ID=$(jq -r '.session_id // empty' <<<"$INPUT" 2>/dev/null) || exit 0

# Which backend a tool name belongs to, as state/delegate.jsonl names it.
backend_of() {
  case "$1" in
    mcp__delegate__ask_agy|mcp__delegate__ask_agy_packet) echo agy ;;
    mcp__delegate__ask_codex) echo codex ;;
    mcp__delegate__ask_heretic) echo heretic ;;
    mcp__ask_local__*) echo ask_local ;;
    mcp__delegate__ask_openai) echo openai ;;
    mcp__delegate__make_image) echo image ;;
    mcp__delegate__make_video) echo video ;;
    mcp__delegate__speak) echo speak ;;
    *) echo "" ;;
  esac
}

# Latest call to backend $1 after epoch time $2, as "ok epoch". ask_local logs to its own file
# with ISO times; everything else is in state/delegate.jsonl with epoch times.
latest_after() {
  if [ "$1" = ask_local ]; then
    [ -f "$ASK_LOCAL_LOG" ] || return 0
    tail -n 500 "$ASK_LOCAL_LOG" | jq -Rr --argjson f "$2" '
        fromjson? | (.ts | tostring | sub("\\.[0-9]+"; "") | sub("\\+00:00$"; "Z") | try fromdateiso8601 catch null) as $t
        | select($t != null and $t > $f) | "\(.ok) \($t)"' 2>/dev/null | tail -n 1
  else
    tail -n 500 "$DELEGATE_LOG" | jq -Rr --arg b "$1" --argjson f "$2" '
        fromjson? | select(.backend == $b and .ts > $f) | "\(.ok) \(.ts)"' 2>/dev/null | tail -n 1
  fi
}

emit() {
  jq -n --arg e "$1" --arg c "$2" '{hookSpecificOutput: {hookEventName: $e, additionalContext: $c}}'
}

# ── UserPromptSubmit: announce a recovery once ───────────────────────────────
if [ "${1:-}" = "--recovered" ]; then
  [ -n "$SESSION_ID" ] && [ -f "$LOG" ] || exit 0
  # Cheap prefilter on every prompt; the jq below does the exact session match.
  grep -qF -- "$SESSION_ID" "$LOG" 2>/dev/null || exit 0
  NOW=$(date +%s)
  # Latest backend failure per backend for this session, last 24 h: "backend ts" lines.
  FAILS=$(jq -Rr --arg s "$SESSION_ID" --argjson since "$((NOW - 86400))" '
      fromjson? | select(.session == $s and .kind == "backend" and .ts >= $since and (.backend // "") != "")
      | "\(.backend) \(.ts)"' "$LOG" 2>/dev/null | sort -k1,1 -k2,2g | awk '{l[$1]=$2} END {for (b in l) print b, l[b]}')
  [ -n "$FAILS" ] || exit 0
  MARKS="$STATE/delegate-trouble-notified"
  MSGS=""
  while read -r b f; do
    [ -n "$b" ] || continue
    mark="$MARKS/${SESSION_ID}-${b}-${f}"
    [ -e "$mark" ] && continue
    # Back only if the newest call since the failure succeeded.
    read -r last_ok ok_ts <<<"$(latest_after "$b" "$f")"
    [ "${last_ok:-}" = true ] || continue
    ok_ts=${ok_ts%.*}; f=${f%.*}
    mkdir -p "$MARKS" 2>/dev/null && : > "$mark" 2>/dev/null
    MSGS+="$b is working again: a call succeeded at $(date -d "@$ok_ts" +%H:%M 2>/dev/null || echo "$ok_ts"), after your failure at $(date -d "@$f" +%H:%M 2>/dev/null || echo "$f"). Move work you shifted off $b back to it. "
  done <<<"$FAILS"
  [ -n "$MSGS" ] || exit 0
  emit UserPromptSubmit "delegate-trouble: $MSGS"
  exit 0
fi

# ── PostToolUse: a delegate call failed ──────────────────────────────────────
# The tool's own top-level result: the object itself, or the JSON text of its first MCP text
# block (observed shape: [{"type":"text","text":"{\"ok\": false, \"error\": ...}"}]). Only that
# level counts: an "error" nested inside a good result (extracted data, a quoted response) is
# not a failure (agy's review, 2026-11-29).
ERR=$(jq -c '
  .tool_response
  | if type == "object" then .
    elif type == "array" then (map(select(type == "object" and .type == "text") | .text | try fromjson catch null)
                               | map(select(type == "object")) | first)
    elif type == "string" then (try fromjson catch null)
    else null end
  | select(type == "object" and .ok != true and has("error")
           and .error != null and .error != false and .error != "")' <<<"$INPUT" 2>/dev/null) || exit 0
[ -n "$ERR" ] || exit 0

TOOL=$(jq -r '.tool_name // "unknown"' <<<"$INPUT" 2>/dev/null)
CWD=$(jq -r '.cwd // empty' <<<"$INPUT" 2>/dev/null)
PROJECT=$(basename "$(git -C "${CWD:-.}" rev-parse --show-toplevel 2>/dev/null || printf '%s' "${CWD:-unknown}")")
CODE=$(jq -r '.error | tostring | .[0:120]' <<<"$ERR")
DETAIL=$(jq -r '(.detail // .problems // "") | tostring | .[0:200]' <<<"$ERR")
BACKEND=$(backend_of "$TOOL")

# Errors the caller causes and can fix itself. Everything else is the backend's trouble.
case "$CODE" in
  brief_lint|bad_arguments|local_only|names_hit|not_allow_listed|no_files|file_not_found|\
  input_too_large|too_large|binary_file|path_refused|no_names_list|packet_too_large|not_text|\
  schema_mismatch|invalid_json|"unknown task"*|"unknown local backend"*) KIND=caller ;;
  agy_paced) KIND=paced ;;   # agy runs at a human pace on purpose (William 11-30)
  *) KIND=backend ;;
esac

if [ -d "$STATE" ]; then
  jq -cn --arg tool "$TOOL" --arg backend "$BACKEND" --arg code "$CODE" --arg detail "$DETAIL" \
        --arg kind "$KIND" --arg project "$PROJECT" --arg session "$SESSION_ID" \
        '{ts: now, tool: $tool, backend: $backend, kind: $kind, error: $code, detail: $detail,
          project: $project, session: $session}' >> "$LOG" 2>/dev/null || true
fi

if [ "$KIND" = paced ]; then
  MSG="delegate-trouble: agy is paced on purpose (William 11-30: use it like a person would), not broken. Send this job to ask_codex now, or retry agy after the result's retry_after seconds. Nothing to report."
elif [ "$KIND" = caller ]; then
  MSG="delegate-trouble: $TOOL refused the call ($CODE). That's the call, not the backend: fix it (the detail says what) and retry, or fall back as the delegate policy says. Don't drop delegation over it."
elif [ "$PROJECT" = "Uncle-J-s-Refinery" ]; then
  MSG="delegate-trouble: $TOOL failed ($CODE: $DETAIL). This repo owns the delegate wrapper: find the cause and fix it, or tell William why you can't. Logged to state/delegate-trouble.jsonl."
else
  MSG="delegate-trouble: $TOOL failed ($CODE: $DETAIL). William's rule: don't quietly give up and do it yourself. Report it to the Refinery session now (ListAgents, then SendMessage to the uncle-j-s-refinery-* session) with the tool, the time, this exact error and what you'll do instead; if none is live, tell William. Then fall back as the delegate policy says. You'll be told here when $TOOL works again. Logged to state/delegate-trouble.jsonl."
fi
emit PostToolUse "$MSG"
exit 0
