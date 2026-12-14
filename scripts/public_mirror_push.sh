#!/usr/bin/env bash
# Push only main and tags to the public GitHub mirror (QF q87). Replaces Gitea's push mirror, which pushes
# every branch (--mirror) and can't filter. Pushes Gitea's main (origin/main after a fetch), fast-forward only:
# never --force, never a delete, never another branch. A GitHub main that isn't an ancestor of ours is
# refused with a log line and an alert. Uses the host's ssh key for the `github` remote; never a CI secret.
#
# usage: public_mirror_push.sh [--check | --print-cron | --install-cron]
#   (none)          fetch, then push main and tags if needed (post-merge hook and the daily cron run this)
#   --check         say what a push would do; push nothing
#   --print-cron    print the daily backstop cron line
#   --install-cron  install or update that line
# Exit: 0 ok / nothing to do / switched off / lock held; 1 refused or failed; 2 usage.
# Off switch: the line `public-mirror-push` in state/disabled-features (stops the plain run only).
set -uo pipefail

ROOT=${PUBLIC_MIRROR_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
REMOTE=${PUBLIC_MIRROR_REMOTE:-github}
LOG=${PUBLIC_MIRROR_LOG:-$ROOT/state/public-mirror.log}
TAG=public-mirror-push
CRON_MARKER="# qf-public-mirror-push"
export GIT_SSH_COMMAND=${GIT_SSH_COMMAND:-ssh -o BatchMode=yes -o ConnectTimeout=20}
export GIT_TERMINAL_PROMPT=0

mode=${1-}
case "$mode" in
  ""|--check|--print-cron|--install-cron) ;;
  *) echo "usage: public_mirror_push.sh [--check | --print-cron | --install-cron]" >&2; exit 2 ;;
esac
(( $# <= 1 )) || { echo "usage: public_mirror_push.sh [--check | --print-cron | --install-cron]" >&2; exit 2; }

cron_line() {
  printf '23 4 * * * cd %q && timeout 300 bash scripts/public_mirror_push.sh >> state/public-mirror.log 2>&1 %s\n' \
    "$ROOT" "$CRON_MARKER"
}
if [[ "$mode" == --print-cron ]]; then cron_line; exit 0; fi
if [[ "$mode" == --install-cron ]]; then
  if ! current=$(LC_ALL=C crontab -l 2>&1); then
    [[ "$current" == "no crontab for "* ]] || { echo "could not read crontab" >&2; exit 1; }
    current=""
  fi
  line=$(cron_line)
  if grep -qxF -- "$line" <<< "$current"; then echo "cron line already present"; exit 0; fi
  { grep -vF -- "$CRON_MARKER" <<< "$current" | sed '/^$/d'; printf '%s\n' "$line"; } | crontab - \
    || { echo "could not write crontab" >&2; exit 1; }
  echo "cron line installed: $line"; exit 0
fi

log() { mkdir -p "${LOG%/*}"; printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$LOG"; printf '%s\n' "$*"; }
alert() {
  [[ "$mode" == --check ]] && return 0   # a dry run reports on stdout only
  local alert_cmd=${PUBLIC_MIRROR_ALERT:-bash $ROOT/scripts/qf-alert.sh}
  # shellcheck disable=SC2086
  $alert_cmd "public mirror: $1" >/dev/null 2>&1 || log "alert failed"
}
git_() { timeout 120 git -C "$ROOT" "$@"; }

if [[ -z "$mode" ]] && grep -qxF "$TAG" "$ROOT/state/disabled-features" 2>/dev/null; then
  echo "switched off by state/disabled-features ($TAG)"; exit 0
fi
mkdir -p "$ROOT/state"
exec 9> "$ROOT/state/public-mirror.lock"
flock -n 9 || { log "another public mirror push is running; skipped"; exit 0; }

git_ fetch -q --tags origin main || { log "FAIL fetch origin main"; alert "fetch from Gitea failed"; exit 1; }
local_main=$(git_ rev-parse --verify -q refs/remotes/origin/main) || { log "FAIL no origin/main"; exit 1; }
remote_list=$(git_ ls-remote --heads "$REMOTE" refs/heads/main) \
  || { log "FAIL ls-remote $REMOTE"; alert "can't reach the $REMOTE remote"; exit 1; }
remote_main=${remote_list%%[[:space:]]*}

push_main=1
if [[ "$remote_main" == "$local_main" ]]; then
  push_main=0
elif [[ -n "$remote_main" ]]; then
  git_ cat-file -e "$remote_main^{commit}" 2>/dev/null || git_ fetch -q "$REMOTE" main 2>/dev/null || true
  if ! git_ merge-base --is-ancestor "$remote_main" "$local_main" 2>/dev/null; then
    log "REFUSED $REMOTE main ${remote_main:0:12} is not an ancestor of origin/main ${local_main:0:12}; no force push"
    alert "REFUSED: GitHub main ${remote_main:0:12} isn't an ancestor of Gitea main; check by hand"
    exit 1
  fi
fi

if [[ "$mode" == --check ]]; then
  if (( push_main )); then echo "would push main ${remote_main:0:12}..${local_main:0:12}"; else echo "main up to date"; fi
  echo "would push tags (fast-forward only)"; exit 0
fi

if (( push_main )); then
  git_ push --porcelain "$REMOTE" "$local_main:refs/heads/main" >/dev/null \
    || { log "FAIL push main ${local_main:0:12}"; alert "push of main failed"; exit 1; }
  log "pushed main ${remote_main:0:12}..${local_main:0:12}"
else
  log "main up to date (${local_main:0:12})"
fi
if ! out=$(git_ push --porcelain "$REMOTE" 'refs/tags/*:refs/tags/*' 2>&1); then
  log "FAIL tag push: $(grep -c '^!' <<< "$out") rejected"
  alert "a tag push was rejected (a tag differs on GitHub); check by hand"
  exit 1
fi
exit 0
