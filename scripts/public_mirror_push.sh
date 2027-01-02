#!/usr/bin/env bash
# Push only main and its tags to the public GitHub mirror (QF q87). Replaces Gitea's push mirror, which pushes
# every branch (--mirror) and can't filter. Pushes Gitea's main (origin/main after a fetch), fast-forward only:
# never --force, never a delete, never another branch. A GitHub main that isn't an ancestor of ours is
# refused with a log line and an alert. A tag goes only if Gitea has it and its commit is in main: a tag on a branch would
# publish that branch. Pushes over HTTPS to the first address in config/qf-public-mirrors.txt
# with gh as the credential helper for that one git command (`gh auth git-credential`): it needs bill's gh login
# (~/.config/gh, repo scope). Global git config and the `github` remote are untouched. Never a CI secret.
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
LOG=${PUBLIC_MIRROR_LOG:-$ROOT/state/public-mirror.log}
TAG=public-mirror-push
CRON_MARKER="# qf-public-mirror-push"
export GIT_TERMINAL_PROMPT=0
# The address (host/owner/repo) lives in config; PUBLIC_MIRROR_URL overrides the whole URL (tests).
if [[ -z "${PUBLIC_MIRROR_URL-}" ]]; then
  address=$(sed -e 's/#.*//' -e 's/[[:space:]]//g' -e '/^$/d' "$ROOT/config/qf-public-mirrors.txt" 2>/dev/null | head -n 1)
  address=${address#https://}; address=${address%.git}
  PUBLIC_MIRROR_URL=${address:+https://$address.git}
fi
REMOTE=$PUBLIC_MIRROR_URL
# Credentials for this command only: clear any configured helper, then ask gh.
CRED=(-c credential.helper= -c "credential.helper=${PUBLIC_MIRROR_CRED_HELPER-!gh auth git-credential}")
# --check proves push rights without pushing; PUBLIC_MIRROR_AUTH_CMD overrides it (tests).
auth_ok() {
  if [[ -n "${PUBLIC_MIRROR_AUTH_CMD-}" ]]; then bash -c "$PUBLIC_MIRROR_AUTH_CMD"; return; fi
  local repo=${REMOTE#https://github.com/}; repo=${repo%.git}
  [[ "$(timeout 30 gh api "repos/$repo" --jq .permissions.push 2>/dev/null)" == true ]]
}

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

# The cron line and the post-merge hook end this script after a time limit. Say so, or the mirror stays behind unheard.
trap 'log "FAIL stopped by the time limit"; alert "stopped by its time limit before it was done"; exit 1' TERM

[[ -n "$REMOTE" ]] || { log "FAIL no public mirror address in config/qf-public-mirrors.txt"; alert "no public mirror address configured"; exit 1; }
git_ fetch -q --tags origin main || { log "FAIL fetch origin main"; alert "fetch from Gitea failed"; exit 1; }
local_main=$(git_ rev-parse --verify -q refs/remotes/origin/main) || { log "FAIL no origin/main"; alert "no origin/main after the fetch"; exit 1; }
gitea_tags=$(git_ ls-remote --tags --refs origin) || { log "FAIL ls-remote --tags origin"; alert "can't list Gitea's tags"; exit 1; }
main_tags=$(git_ tag --merged "$local_main") || { log "FAIL git tag --merged"; alert "can't list main's tags"; exit 1; }
tags=() kept=()
while IFS= read -r tag; do
  [[ -n "$tag" ]] || continue
  if grep -qxF -- "$tag" <<< "$main_tags"; then tags+=("refs/tags/$tag:refs/tags/$tag"); else kept+=("$tag"); fi
done < <(sed 's,^[^[:space:]]*[[:space:]]*refs/tags/,,' <<< "$gitea_tags")
remote_list=$(git_ "${CRED[@]}" ls-remote --heads "$REMOTE" refs/heads/main) \
  || { log "FAIL ls-remote $REMOTE"; alert "can't reach the public mirror"; exit 1; }
remote_main=${remote_list%%[[:space:]]*}

push_main=1
if [[ "$remote_main" == "$local_main" ]]; then
  push_main=0
elif [[ -n "$remote_main" ]]; then
  git_ cat-file -e "$remote_main^{commit}" 2>/dev/null || git_ "${CRED[@]}" fetch -q "$REMOTE" main 2>/dev/null || true
  if ! git_ merge-base --is-ancestor "$remote_main" "$local_main" 2>/dev/null; then
    log "REFUSED $REMOTE main ${remote_main:0:12} is not an ancestor of origin/main ${local_main:0:12}; no force push"
    alert "REFUSED: GitHub main ${remote_main:0:12} isn't an ancestor of Gitea main; check by hand"
    exit 1
  fi
fi

if [[ "$mode" == --check ]]; then
  if auth_ok; then echo "push rights: yes"; else echo "push rights: NO (gh auth status; or a write deploy key)"; exit 1; fi
  if (( push_main )); then echo "would push main ${remote_main:0:12}..${local_main:0:12}"; else echo "main up to date"; fi
  echo "would push ${#tags[@]} tag(s) (fast-forward only)"
  (( ${#kept[@]} == 0 )) || echo "not pushed, their commits aren't in main: ${kept[*]}"
  exit 0
fi

if (( push_main )); then
  git_ "${CRED[@]}" push --porcelain "$REMOTE" "$local_main:refs/heads/main" >/dev/null \
    || { log "FAIL push main ${local_main:0:12}"; alert "push of main failed"; exit 1; }
  log "pushed main ${remote_main:0:12}..${local_main:0:12}"
else
  log "main up to date (${local_main:0:12})"
fi
if (( ${#tags[@]} )) && ! out=$(git_ "${CRED[@]}" push --porcelain "$REMOTE" "${tags[@]}" 2>&1); then
  log "FAIL tag push: $(grep -c '^!' <<< "$out") rejected"
  alert "a tag push was rejected (a tag differs on GitHub); check by hand"
  exit 1
fi
exit 0
