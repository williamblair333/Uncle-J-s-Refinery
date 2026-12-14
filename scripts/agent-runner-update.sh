#!/usr/bin/env bash
# agent-runner-update.sh <runner>: fast-forward agent's runner checkout to the base repo's main (QF f6 run 2).
# agent's 03:00 cron line runs this, then auto-maintain from the runner whatever this returns.
# See RUNBOOKS "Nightly maintenance in the agent clone".
#   - Refuses a runner whose tracked files changed, and anything that isn't a fast-forward.
#   - Any failure prints one line to stderr (the cron log) and sends one Telegram alert, then exits 1. The keys come
#     from UJ_SECRETS_FILE (agent's work clone's secrets file), so a stale runner is never silent.
#   - RUNNER_UPDATE_ALERT (tests) replaces the alert command; it gets the text as its one argument.
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNNER=${1:-}

stamp() { date '+%F %T'; }
g() { git -C "$RUNNER" -c core.hooksPath=/dev/null -c core.fsmonitor=false "$@"; }

send_alert() {
  if [[ -n "${RUNNER_UPDATE_ALERT:-}" ]]; then
    # shellcheck disable=SC2086
    $RUNNER_UPDATE_ALERT "$1"
    return
  fi
  [[ -n "${UJ_SECRETS_FILE:-}" && -f "$UJ_SECRETS_FILE" ]] || return 1
  (
    set -a
    # shellcheck source=/dev/null
    source "$UJ_SECRETS_FILE"
    set +a
    # shellcheck source=lib/notify.sh
    source "$SCRIPT_DIR/../lib/notify.sh"
    notify_send_text "$1"
  )
}

fail() {
  local head
  head=$(g rev-parse --short HEAD 2>/dev/null || echo '?')
  printf '%s runner-update FAIL: %s (runner stays at %s)\n' "$(stamp)" "$1" "$head" >&2
  send_alert "agent runner not updated: $1. Tonight's maintenance runs on $head." >/dev/null 2>&1 \
    || printf '%s runner-update: alert failed\n' "$(stamp)" >&2
  exit 1
}

[[ "$RUNNER" == /* && -d "$RUNNER/.git" ]] || fail "not a checkout: ${RUNNER:-<none>}"
status=$(g status --porcelain --untracked-files=no 2>/dev/null) || fail "cannot read git status of $RUNNER"
[[ -z "$status" ]] || fail "tracked files changed in $RUNNER"
g fetch -q origin main || fail "fetch of origin main failed"
old=$(g rev-parse HEAD) || fail "cannot read HEAD"
new=$(g rev-parse FETCH_HEAD) || fail "cannot read FETCH_HEAD"
g merge-base --is-ancestor "$old" "$new" || fail "origin main is not a fast-forward of HEAD"
if [[ "$old" != "$new" ]]; then
  g checkout -q --detach "$new" || fail "checkout of origin main failed"
fi
printf '%s runner-update ok %s..%s\n' "$(stamp)" "${old:0:12}" "${new:0:12}"
