#!/usr/bin/env bash
# delegate-trouble.sh — make delegate failures get reported, and recoveries get announced.
#
# Two modes, both wired with `|| exit 0` so a broken script never blocks anything:
#   PostToolUse (mcp__delegate__.* | mcp__ask_local__.*), no argument:
#     a call that came back with an error is logged to state/delegate-trouble.jsonl, and the
#     session is told what to do: a backend failure gets reported to the Refinery session
#     (SendMessage) before falling back; a caller error (bad brief, refused path) gets fixed.
#   UserPromptSubmit, `--recovered`:
#     for this session's backend failures in the last 24 h, announce recovery once when the
#     latest call to the failed model succeeds. Failures without a model use the backend's
#     latest call. Success on other models can trigger a separate fallback notice.
#
# Why: 2026-11-29 William: sessions hit trouble with agy, Codex or the local models and "just
# give up". They do the work themselves and nobody hears about it, so the cause never gets
# fixed: agy's login had been expired for a week, read as quota, and Heretic's container was
# gone. And when a backend came back, nobody told the sessions that had moved off it.
#
# The log keeps no prompt or result text: tool, kind, error code, a 200-char detail, project,
# session id, and model when present. healthcheck.sh summarises the last 24 h at session start.
[[ "${DELEGATE_TROUBLE:-}" == "off" ]] && exit 0  # docs/discipline-hooks.md, "Switch one off"
set -uo pipefail

PROJ_ROOTS="${UNCLE_J_PROJ_ROOT:+$UNCLE_J_PROJ_ROOT }/opt/proj /c/opt/proj"
LOG_ROOT=/opt/proj
for _cand in $PROJ_ROOTS; do
  [ -d "$_cand" ] && { LOG_ROOT="$_cand"; break; }
done
STATE="$LOG_ROOT/Uncle-J-s-Refinery/state"
LOG_DIR="$STATE"
if [ -n "${UJ_HOOK_STATE_DIR:-}" ]; then
  LOG_DIR="$UJ_HOOK_STATE_DIR"
  mkdir -p -- "$LOG_DIR" 2>/dev/null || true
elif [ -n "${UJ_HOOK_LOG:-}" ]; then
  LOG_DIR=$(dirname -- "$UJ_HOOK_LOG")
fi
LOG="$LOG_DIR/delegate-trouble.jsonl"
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

# Print the latest matching call as "ok epoch", then any fallback models on the next line.
# ask_local uses its own log and ISO times.
calls_after() {
  local log="$DELEGATE_LOG"
  [ "$1" != ask_local ] || log="$ASK_LOCAL_LOG"
  [ -f "$log" ] || return 0
  if [ -n "$3" ]; then
    cat "$log"
  else
    tail -n 500 "$log"
  fi | jq -Rn -r --arg b "$1" --argjson f "$2" --arg m "$3" '
    [inputs | fromjson? | objects
      | if $b == "ask_local" then
          .ts |= (tostring | sub("\\.[0-9]+"; "") | sub("\\+00:00$"; "Z") | try fromdateiso8601 catch null)
        else select(.backend == $b) end
      | select((.ts | type) == "number" and .ts > $f)] as $calls
    | [$calls[] | select($m == "" or .model == $m)] as $matching
    | ($matching | if $m == "" then last else max_by(.ts) end | "\(.ok) \(.ts)"),
      (if $m != "" and (any($matching[]; .ok == true) | not) then
        [$calls[] | select(.ok == true and .model != $m) | .model | strings | select(length > 0)]
        | unique | join(", ")
      else "" end)' 2>/dev/null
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
  # Latest failure per backend and model for this session in the last 24 h.
  FAILS=$(jq -Rn -r --arg s "$SESSION_ID" --argjson since "$((NOW - 86400))" '
      [inputs | fromjson? | objects
        | select(.session == $s and .kind == "backend" and .ts >= $since and (.backend // "") != "")
        | .model //= ""]
      | group_by([.backend, .model])[] | max_by(.ts)
      | "\(.backend)\t\(.ts)\t\(.model)"' "$LOG" 2>/dev/null) || exit 0
  [ -n "$FAILS" ] || exit 0
  MARKS="$LOG_DIR/delegate-trouble-notified"
  MSGS=""
  while IFS=$'\t' read -r b f model; do
    mark="$MARKS/${SESSION_ID}-${b}-${f}"
    target="$b"
    if [ -n "$model" ]; then
      model_key=$(jq -nr --arg m "$model" '$m | @uri') || continue
      fallback_mark="$mark-fallback-$model_key"
      mark="$mark-model-$model_key"
      target="$b ($model)"
    fi
    [ -e "$mark" ] && continue
    calls=$(calls_after "$b" "$f" "$model") || continue
    read -r last_ok ok_ts <<<"${calls%%$'\n'*}"
    failed_at=$(date -d "@${f%.*}" +%H:%M 2>/dev/null || echo "${f%.*}")
    if [ "${last_ok:-}" = true ]; then
      ok_ts=${ok_ts%.*}
      MSGS+="$target is working again: a call succeeded at $(date -d "@$ok_ts" +%H:%M 2>/dev/null || echo "$ok_ts"), after your failure at $failed_at. Move work you shifted off $target back to it. "
    elif [ -n "$model" ] && [[ "$calls" == *$'\n'* ]] && [ -n "${calls#*$'\n'}" ] && [ ! -e "$fallback_mark" ]; then
      fallback_models=${calls#*$'\n'}
      mark="$fallback_mark"
      MSGS+="$b answered on fallback model(s) $fallback_models since your $model failure at $failed_at, but $model hasn't succeeded yet; keep pinned work elsewhere. "
    else
      continue
    fi
    mkdir -p "$MARKS" 2>/dev/null && : > "$mark" 2>/dev/null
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
MODEL=$(jq -r '.model | strings' <<<"$ERR")

# Errors the caller causes and can fix itself. Everything else is the backend's trouble.
case "$CODE" in
  brief_lint|bad_arguments|local_only|names_hit|not_allow_listed|no_files|file_not_found|\
  input_too_large|too_large|binary_file|path_refused|no_names_list|packet_too_large|not_text|\
  schema_mismatch|invalid_json|cwd_missing|"local model cannot read files or edit"|\
  "agy used more than "*"Ask a narrower question"*|"unknown task"*|"unknown local backend"*) KIND=caller ;;
  agy_paced) KIND=paced ;;   # agy runs at a human pace on purpose (William 11-30)
  *) KIND=backend ;;
esac

if [ -d "$LOG_DIR" ]; then
  jq -cn --arg tool "$TOOL" --arg backend "$BACKEND" --arg code "$CODE" --arg detail "$DETAIL" \
        --arg kind "$KIND" --arg project "$PROJECT" --arg session "$SESSION_ID" --arg model "$MODEL" \
        '{ts: now, tool: $tool, backend: $backend, kind: $kind, error: $code, detail: $detail,
          project: $project, session: $session}
          | if $model == "" then . else . + {model: $model} end' >> "$LOG" 2>/dev/null || true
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
