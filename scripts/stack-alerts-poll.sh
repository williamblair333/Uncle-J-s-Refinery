#!/usr/bin/env bash
# Every-2-min poll job: check for user's Telegram reply, upgrade if approved.
# Cron runs this; stdout/stderr go to state/stack-alerts.log.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_ROOT="${QF_STACK_ALERTS_POLL_ROOT:-$(cd "$SCRIPT_DIR/.." && pwd)}"
source "$SCRIPT_DIR/lib/uj_paths.sh"
uj_paths "$PROJ_ROOT"
# Off switch in this job's own state dir (UJ_STATE: the repo's state/ unless UJ_STATE_DIR moves it).
if grep -qxF "uncle-j-stack-alerts-poll" "$UJ_STATE/disabled-features" 2>/dev/null; then
  printf 'switched off by state/disabled-features (%s)\n' "uncle-j-stack-alerts-poll"
  exit 0
fi
STATE_FILE="$UJ_STATE/stack-alerts-pending.json"
LOG_FILE="$UJ_STATE/stack-alerts.log"
ENV_FILE="$UJ_SECRETS"
CLAUDE_BIN="${CLAUDE_BIN:-$(command -v claude 2>/dev/null || echo "claude")}"

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG_FILE"; }

# No pending state — nothing to do
[[ -f "$STATE_FILE" ]] || exit 0

# Load config
[[ -f "$ENV_FILE" ]] && set -a && source "$ENV_FILE" && set +a

source "$PROJ_ROOT/lib/notify.sh"

# Read state
message_id=$(python3 -c "import sys,json; print(json.load(open(sys.argv[1]))['message_id'])" "$STATE_FILE")
sent_at=$(python3 -c "import sys,json; print(json.load(open(sys.argv[1]))['sent_at'])" "$STATE_FILE")
packages=$(python3 -c "import sys,json; print(json.dumps(json.load(open(sys.argv[1]))['packages']))" "$STATE_FILE")

# Check for reply FIRST — so a click right at the expiry boundary isn't lost
reply=$(notify_poll_reply "$message_id")

# Only check expiry when there's no actionable reply
if [[ "$reply" == "pending" ]]; then
  expired=$(python3 - "$sent_at" "${ALERT_EXPIRY_MINUTES:-60}" << 'PYEOF'
import sys, datetime
sent_at_str, expiry_min = sys.argv[1], int(sys.argv[2])
try:
    sent_at = datetime.datetime.strptime(sent_at_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    elapsed = (datetime.datetime.now(datetime.timezone.utc) - sent_at).total_seconds() / 60
    print("true" if elapsed > expiry_min else "false")
except Exception:
    print("true")
PYEOF
  )
  if [[ "$expired" == "true" ]]; then
    log "Alert window expired (>${ALERT_EXPIRY_MINUTES:-60} min). Cleaning up state."
    rm -f "$STATE_FILE"
    exit 0
  fi
fi

case "$reply" in
  pending)
    exit 0
    ;;
  rejected)
    log "User skipped upgrade. Cleaning up state."
    rm -f "$STATE_FILE"
    notify_send_text "⏭ Upgrade skipped. Will check again tomorrow." || true
    exit 0
    ;;
  approved)
    log "User approved upgrade. Invoking Claude to upgrade packages..."
    rm -f "$STATE_FILE"

    pkg_list=$(python3 -c "import sys,json; print(' '.join(json.loads(sys.argv[1])))" "$packages")
    upgrade_flags=$(python3 -c "import sys,json; print(' '.join('--upgrade-package ' + p for p in json.loads(sys.argv[1])))" "$packages")

    upgrade_prompt="Upgrade these git-tracked packages in the Uncle J's Refinery venv to their latest HEAD commits.
Run exactly: cd $PROJ_ROOT && uv lock $upgrade_flags && uv sync --inexact
Git is the golden reference — do not use uv pip install --upgrade.
Then check if any commit messages for these packages require changes to CLAUDE.md.
Respond with one sentence: what was upgraded (include short SHAs) and whether CLAUDE.md needed changes."

    if ! result=$("$CLAUDE_BIN" --allowed-tools 'Bash' -p "$upgrade_prompt" 2>/dev/null); then
      result="Upgrade command failed — check logs and run manually: cd $PROJ_ROOT && uv lock $upgrade_flags && uv sync --inexact"
    fi

    log "Upgrade result: $result"
    notify_send_text "🔧 $result" || true
    ;;
esac
