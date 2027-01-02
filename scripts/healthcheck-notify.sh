#!/usr/bin/env bash
# Daily cron: run healthcheck and notify Will via Telegram on failures.
# Exits 0 always — cron must not fail loudly on transient issues.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_ROOT="${QF_HEALTHCHECK_NOTIFY_ROOT:-$(cd "$SCRIPT_DIR/.." && pwd)}"
if grep -qxF "uncle-j-healthcheck-notify" "$PROJ_ROOT/state/disabled-features" 2>/dev/null; then
    printf 'switched off by state/disabled-features (%s)\n' "uncle-j-healthcheck-notify"
    exit 0
fi
ENV_FILE="$PROJ_ROOT/.env"
LOG="$PROJ_ROOT/state/healthcheck-notify.log"

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG"; }

mkdir -p "$PROJ_ROOT/state"
[[ -f "$ENV_FILE" ]] && set -a && source "$ENV_FILE" && set +a

if [[ -z "${TELEGRAM_BOT_TOKEN:-}" || -z "${TELEGRAM_CHAT_ID:-}" ]]; then
    log "Missing Telegram credentials — skipping."
    exit 0
fi

source "$PROJ_ROOT/lib/notify.sh"

# cron's PATH has no ~/.local/bin, where claude is installed; without it both MCP checks fail every morning.
[[ -d "${HOME:-}/.local/bin" ]] && PATH="$PATH:$HOME/.local/bin"

log "Running healthcheck..."
# Capture stdout+stderr merged; healthcheck exits 1 on failure. It takes about 20 seconds. Without a limit, one
# that hangs is never reported: this script would wait with it.
HC_LIMIT="${QF_HEALTHCHECK_LIMIT:-900}"
HC_OUT=""
trap '[[ -z "$HC_OUT" ]] || rm -f "$HC_OUT"' EXIT
run_healthcheck() {
    # To a file, not $( ): that waits until every program holding the output is gone, also one that ignores the stop
    # signal. A new file each time, so such a program can't write into the second check's output.
    HC_OUT=$(mktemp)
    timeout -k 10 "$HC_LIMIT" bash "$PROJ_ROOT/healthcheck.sh" > "$HC_OUT" 2>&1 && HC_EXIT=0 || HC_EXIT=$?
    FULL_OUTPUT=$(cat "$HC_OUT")
    rm -f "$HC_OUT"
    if [[ "$HC_EXIT" -eq 124 || "$HC_EXIT" -eq 137 ]]; then
        FULL_OUTPUT="    X   the health check didn't finish within $HC_LIMIT seconds; its last line: $(tail -1 <<< "$FULL_OUTPUT")
$FULL_OUTPUT"
    fi
}
run_healthcheck

# A stale jcodemunch index is the one failure this job can fix itself. A direct
# commit to main after the 03:10 reindex cron, with no session or merge since,
# leaves the stamp behind HEAD — the session-start and post-merge routes never
# fire. Reindex and re-check once before telling anyone.
if [[ "$HC_EXIT" -ne 0 ]] && printf '%s\n' "$FULL_OUTPUT" \
        | grep -qE 'X +jcodemunch index (is [0-9?]+ commit\(s\) stale|has never been stamped)'; then
    log "jcodemunch index stale — reindexing before reporting"
    if bash "$PROJ_ROOT/scripts/jcodemunch-reindex.sh" >> "$LOG" 2>&1; then
        log "jcodemunch reindex OK — re-running healthcheck"
        run_healthcheck
    else
        log "jcodemunch reindex FAILED — reporting original result"
    fi
fi

if [[ "$HC_EXIT" -eq 0 ]]; then
    log "Healthcheck passed — no notification sent."
    exit 0
fi

# Extract failure detail lines (written by bad() as "    X   <reason>")
FAILURES=$(printf '%s\n' "$FULL_OUTPUT" | grep -E '^\s+X\s+' | sed 's/^\s*X\s*//' | head -8 || true)
# Extract machine summary from final HEALTHCHECK line
SUMMARY=$(printf '%s\n' "$FULL_OUTPUT" | grep '^HEALTHCHECK:' | tail -1 || true)
FAIL_COUNT=$(printf '%s\n' "$SUMMARY" | grep -oP '(?<=fail \()\d+' || echo "?")

MSG="🔴 <b>Health check failed</b> (${FAIL_COUNT} issue(s))"
if [[ -n "$FAILURES" ]]; then
    # The message is HTML: with a bare < or & in a failure line Telegram refuses all of it.
    MSG="${MSG}
$(printf '%s\n' "$FAILURES" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g; s/^/• /')"
fi
MSG="${MSG}

Run <code>/health</code> for details."

log "Sending failure notification (${FAIL_COUNT} issue(s))"
# Log WHICH checks failed, not just how many. Until now the only copy of that
# detail was the Telegram message, so this log recorded twenty consecutive
# failures (2026-08-03 → 2026-08-28) that could not be told apart or triaged
# after the fact. $FAILURES holds bad() lines only; the credentials check sends
# its matched lines to stderr without an X prefix, so no secret reaches here.
if [[ -n "$FAILURES" ]]; then
    while IFS= read -r line; do
        [[ -n "$line" ]] && log "  X $line"
    done <<< "$FAILURES"
fi
notify_send_text "$MSG" || log "ERROR: Failed to send Telegram notification"
