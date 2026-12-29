#!/usr/bin/env bash
# PreToolUse hook for self-work budget — nudges Claude sessions to delegate
# to Codex / agy / Heretic / local models instead of doing all work themselves.
# FAIL OPEN: no jq, unparseable stdin, unwritable state -> allow.
[[ "${SELF_WORK_BUDGET:-}" == "off" ]] && exit 0  # docs/discipline-hooks.md, "Switch one off"
set -uo pipefail

command -v jq >/dev/null 2>&1 || exit 0

INPUT=$(cat) || exit 0
[ -n "$INPUT" ] || exit 0

# Parse tool_name, session_id, cwd, CLAUDE-ONLY flag, delegation command flag, target path
# and the Bash command (newlines flattened so readarray keeps one line per field) in one jq call
readarray -t PARSED < <(
  printf '%s' "$INPUT" | jq -r '
    (.tool_name // ""),
    (.session_id // ""),
    (.cwd // ""),
    (if (.tool_name == "Bash" and ((.tool_input.command // "") | contains("CLAUDE-ONLY:"))) then "1" else "0" end),
    (if (.tool_name == "Bash" and (((.tool_input.command // "") | try test("(^|[\n;&|])\\s*([A-Za-z_][A-Za-z0-9_]*=\\S*\\s+)*((\\S*python[0-9.]*|uv\\s+run)\\s+([^\n;&|]*\\s+)?\\S*scripts/(ask_agy|referee)\\.py|just\\s+([^\n;&|]*\\s+)?(agy|referee|\\S*scripts/(ask_agy|referee)\\.py)|(\\./|/\\S*/)?scripts/(ask_agy|referee)\\.py|(\\S*/)?codex\\s+exec)\\b") catch false))) then "1" else "0" end),
    ((.tool_input.file_path // .tool_input.path // .tool_input.notebook_path // "") | tostring | gsub("[\r\n]"; " ")),
    (if .tool_name == "Bash" then ((.tool_input.command // "") | tostring | gsub("[\r\n]"; " ")) else "" end)
  ' 2>/dev/null
) || exit 0

[ "${#PARSED[@]}" -ge 7 ] || exit 0

TOOL_NAME="${PARSED[0]}"
SESSION_ID="${PARSED[1]}"
CWD="${PARSED[2]}"
HAS_CLAUDE_ONLY="${PARSED[3]}"
IS_BASH_DELEGATE="${PARSED[4]}"
TARGET_PATH="${PARSED[5]}"
BASH_CMD="${PARSED[6]}"

# session_id and tool_name are required to track state; fail open if missing
[ -n "$TOOL_NAME" ] && [ -n "$SESSION_ID" ] || exit 0

# Clean session_id for use as a filename
SAFE_SESSION=$(basename "$SESSION_ID")
[ -n "$SAFE_SESSION" ] || exit 0

SELF_WORK_DIR="${SELF_WORK_DIR:-${HOME:-/nonexistent}/.claude/state/self-work}"
COUNT_FILE="$SELF_WORK_DIR/$SAFE_SESSION.count"
STATE_LOG="${SELF_WORK_LOG:-${HOME:-/nonexistent}/.claude/state/self-work.jsonl}"
BUDGET="${SELF_WORK_BUDGET:-20}"
[[ "$BUDGET" =~ ^[0-9]+$ ]] || BUDGET=20
MAX_LOG_BYTES="${SELF_WORK_LOG_MAX_BYTES:-5242880}"
[[ "$MAX_LOG_BYTES" =~ ^[0-9]+$ ]] || MAX_LOG_BYTES=5242880
PRUNE_DAYS="${SELF_WORK_PRUNE_DAYS:-7}"
[[ "$PRUNE_DAYS" =~ ^[0-9]+$ ]] || PRUNE_DAYS=7
# The delegate server's local-only list, found from this hook's real location (it is
# symlinked into ~/.claude/hooks). Missing list -> nothing is local-only, old behaviour.
HOOK_REAL=$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "")
LOCAL_ONLY_FILE="${SELF_WORK_LOCAL_ONLY_FILE:-${HOOK_REAL:+$(dirname "$HOOK_REAL")/../../config/delegate-local-only.txt}}"

log_decision() {  # $1 decision (allow/deny/delegate/local_only) — logging must never fail the hook
  local decision="$1"
  local ts sess proj clean_tool clean_proj log_size
  {
    if [ -d "$SELF_WORK_DIR" ]; then
      find "$SELF_WORK_DIR" -maxdepth 1 -name "*.count" -type f -mtime +"$PRUNE_DAYS" -delete 2>/dev/null || true
    fi
    ts=$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date +%Y-%m-%dT%H:%M:%SZ)
    sess="${SESSION_ID:0:8}"
    proj=""
    if [ -n "$CWD" ]; then
      proj=$(basename "$CWD" 2>/dev/null || echo "")
      case "$proj" in
        parley-seat-*) proj="parley-seat" ;;
      esac
    fi
    clean_tool=${TOOL_NAME//\\/\\\\}
    clean_tool=${clean_tool//\"/\\\"}
    clean_proj=${proj//\\/\\\\}
    clean_proj=${clean_proj//\"/\\\"}
    mkdir -p "$(dirname "$STATE_LOG")" && {
      if [ -f "$STATE_LOG" ]; then
        log_size=$(wc -c < "$STATE_LOG" 2>/dev/null || echo 0)
        log_size=${log_size//[!0-9]/}
        if [ -n "$log_size" ] && [ "$log_size" -gt "$MAX_LOG_BYTES" ]; then
          mv -f "$STATE_LOG" "${STATE_LOG}.1" 2>/dev/null || true
        fi
      fi
      printf '{"ts":"%s","decision":"%s","tool":"%s","project":"%s","session":"%s"}\n' \
        "$ts" "$decision" "$clean_tool" "$clean_proj" "$sess" >> "$STATE_LOG"
    }
  } 2>/dev/null || true
}

# Is this call's work under a local-only root? Then agy/OpenAI may not take it, and a
# deny that a retry always passes costs a turn and buys nothing (agy friction review, 11-06).
# Checks the target path, the session cwd, and, for Bash, any root named in the command.
local_only_work() {
  local line root rel
  [ -n "$LOCAL_ONLY_FILE" ] && [ -f "$LOCAL_ONLY_FILE" ] || return 1
  rel="$TARGET_PATH"
  if [ -n "$rel" ] && [ "${rel:0:1}" != "/" ] && [ -n "$CWD" ]; then
    rel="$CWD/$rel"
  fi
  while IFS= read -r line || [ -n "$line" ]; do
    root="${line%%#*}"
    root="${root#"${root%%[![:space:]]*}"}"
    root="${root%"${root##*[![:space:]]}"}"
    [ -n "$root" ] || continue
    root="${root/#\~/${HOME:-}}"
    root="${root%/}"
    [ -n "$root" ] || continue
    for p in "$rel" "$CWD"; do
      [ -n "$p" ] || continue
      case "$p" in
        "$root"|"$root"/*) return 0 ;;
      esac
    done
    if [ -n "$BASH_CMD" ]; then
      case "$BASH_CMD" in
        *"$root"*) return 0 ;;
      esac
    fi
  done < "$LOCAL_ONLY_FILE"
  return 1
}

# 1. Delegation tool or Bash running delegation scripts: reset counter to 0, log delegate, allow
is_delegation=0
case "$TOOL_NAME" in
  mcp__delegate__ask_codex|mcp__delegate__ask_agy|mcp__delegate__ask_agy_packet|mcp__delegate__ask_heretic|mcp__delegate__ask_openai|\
  mcp__ask_local__ask_local|mcp__ask_local__summarize_local|mcp__ask_local__extract_local)
    is_delegation=1
    ;;
esac

if [ "$TOOL_NAME" = "Bash" ] && [ "$IS_BASH_DELEGATE" = "1" ]; then
  is_delegation=1
fi

if [ "$is_delegation" = "1" ]; then
  if ! { mkdir -p "$SELF_WORK_DIR" && echo 0 > "$COUNT_FILE"; } 2>/dev/null; then
    log_decision allow
    exit 0
  fi
  log_decision delegate
  exit 0
fi

# 2. Bash command containing CLAUDE-ONLY: allowed without counting
if [ "$TOOL_NAME" = "Bash" ] && [ "$HAS_CLAUDE_ONLY" = "1" ]; then
  log_decision allow
  exit 0
fi

# 3. Self-work tools: increment count. When count exceeds BUDGET: remind once, reset to 0
case "$TOOL_NAME" in
  Read|Edit|Write|MultiEdit|NotebookEdit|Bash|Grep|Glob)
    # Local-only work is not counted: it can't legally be handed to agy.
    if local_only_work; then
      log_decision local_only
      exit 0
    fi
    current=0
    if [ -f "$COUNT_FILE" ]; then
      raw_count=$(cat "$COUNT_FILE" 2>/dev/null || echo 0)
      if [[ "$raw_count" =~ ^[0-9]+$ ]]; then
        current=$raw_count
      fi
    fi
    count=$((current + 1))
    # Edit-family calls count but don't carry the reminder: mid-edit is the wrong
    # moment to hand work off. The over-budget count carries to the next
    # Read/Bash/Grep/Glob.
    case "$TOOL_NAME" in
      Edit|Write|MultiEdit|NotebookEdit) is_edit=1 ;;
      *) is_edit=0 ;;
    esac
    if [ "$count" -gt "$BUDGET" ] && [ "$is_edit" = "0" ]; then
      if ! { mkdir -p "$SELF_WORK_DIR" && echo 0 > "$COUNT_FILE"; } 2>/dev/null; then
        log_decision allow
        exit 0
      fi
      # A reminder, not a deny (2026-12-21). Over 12-07..21 the deny fired 856 times: 531 times the
      # session resent the same command and 56 times it delegated next. No permissionDecision here:
      # "allow" would skip the permission prompt for whatever command this call happens to be.
      log_decision remind
      printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":"Self-work budget: %d tool calls without delegating. This call went through; nothing to retry. If a bounded piece is coming up, hand it off. Local first (free, private): summarize_local(path=) to skim a file, extract_local for fields, ask_local to classify or draft; check it before acting, and never for code changes, review or a final answer. Everything else: ask_agy(task=code|hard|review), then ask_codex when agy is paced or exhausted."}}\n' "$count"
      exit 0
    fi

    if ! { mkdir -p "$SELF_WORK_DIR" && echo "$count" > "$COUNT_FILE"; } 2>/dev/null; then
      log_decision allow
      exit 0
    fi
    log_decision allow
    exit 0
    ;;
esac

# 4. Everything else: allow, no count
log_decision allow
exit 0
