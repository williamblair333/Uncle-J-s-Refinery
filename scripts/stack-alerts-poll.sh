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

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG_FILE"; }

# No pending state — nothing to do
[[ -f "$STATE_FILE" ]] || exit 0

# Only one poll can consume or act on the pending reply at a time.
exec 8>>"${STATE_FILE}.lock"
flock -n 8 || exit 0
[[ -f "$STATE_FILE" ]] || exit 0

# Load config
[[ -f "$ENV_FILE" ]] && set -a && source "$ENV_FILE" && set +a

source "$PROJ_ROOT/lib/notify.sh"

report_upgrade() {
  local html
  log "Upgrade result: $1" || true
  html=$(sed 's/\&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g' <<< "$1")
  notify_send_text "$html" || true
}

# QF f6: may this job sync the venv in $1? A sync only means something on a live stack: a checkout with a .venv,
# both owned by the user running this. A job user's PR-only clone (agent's, after the cutover) has no venv, and
# syncing one there would report "upgraded" while the live stack stayed put. Ownership, not a username, so other
# hosts and a successor's login work unchanged. STACK_ALERTS_SYNC_USER, when set, names the only user allowed.
sync_allowed() {
  local me; me=$(id -un 2>/dev/null) || return 1
  if [[ -n "${STACK_ALERTS_SYNC_USER-}" ]]; then [[ "$me" == "$STACK_ALERTS_SYNC_USER" ]]; return; fi
  [[ -d "$1/.venv" && ! -L "$1/.venv" ]] || return 1
  [[ "$(stat -c %U -- "$1" 2>/dev/null)" == "$me" && "$(stat -c %U -- "$1/.venv" 2>/dev/null)" == "$me" ]]
}

# QF q93: a job clone's origin is a fork, so its uv.lock PR goes to the base repo its `upstream` remote names.
# Prints owner/name, or nothing when there is no upstream remote; fails on an upstream URL it can't read.
upstream_repo_of() {
  local url path
  url=$(git -C "$1" remote get-url upstream 2>/dev/null) || return 0
  [[ "$url" == http://* || "$url" == https://* ]] || return 1
  path=${url#*://}; path=${path#*/}; path=${path%/}; path=${path%.git}
  [[ "$path" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || return 1
  printf '%s\n' "$path"
}

# QF q93: is uv.lock in $1 tracked and identical to HEAD (index and work tree)? Only then may poll restore it.
lock_clean() {
  git -C "$1" ls-files --error-unmatch -- uv.lock >/dev/null 2>&1 &&
    git -C "$1" diff --quiet HEAD -- uv.lock 2>/dev/null &&
    git -C "$1" diff --cached --quiet -- uv.lock 2>/dev/null
}

save_approval() {
  local state_tmp
  state_tmp=$(mktemp "${STATE_FILE}.XXXXXX") || return 1
  if python3 - "$STATE_FILE" > "$state_tmp" <<'PYEOF'
import json, sys
with open(sys.argv[1]) as state:
    pending = json.load(state)
pending["approved"] = True
print(json.dumps(pending, indent=2))
PYEOF
  then
    mv -f -- "$state_tmp" "$STATE_FILE" && return 0
  fi
  rm -f -- "$state_tmp"
  return 1
}

# Read state
message_id=$(python3 -c "import sys,json; print(json.load(open(sys.argv[1]))['message_id'])" "$STATE_FILE")
sent_at=$(python3 -c "import sys,json; print(json.load(open(sys.argv[1]))['sent_at'])" "$STATE_FILE")
saved_approval=$(python3 - "$STATE_FILE" <<'PYEOF'
import json, sys
with open(sys.argv[1]) as state:
    print(json.load(state).get("approved") is True)
PYEOF
)

# Check for reply FIRST — so a click right at the expiry boundary isn't lost
if [[ "$saved_approval" == True ]]; then
  reply=approved
else
  reply=$(notify_poll_reply "$message_id")
fi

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
    work_dir=${STACK_ALERTS_WORK_DIR-"$PROJ_ROOT"}
    pr_mode=${STACK_ALERTS_PR_MODE-0}

    if [[ "$work_dir" != /* || ! -d "$work_dir" ]]; then
      result="Upgrade refused: STACK_ALERTS_WORK_DIR must be an absolute existing directory."
    elif [[ ! -f "$work_dir/pyproject.toml" ]]; then
      result="Upgrade refused: missing pyproject.toml in $work_dir."
    elif [[ "$pr_mode" != 0 && "$pr_mode" != 1 ]]; then
      result="Upgrade refused: STACK_ALERTS_PR_MODE must be 0 or 1."
    elif [[ "$pr_mode" == 0 ]] && ! sync_allowed "$work_dir"; then
      result="Upgrade refused: as $(id -un 2>/dev/null || echo '?') only the PR path is allowed here (STACK_ALERTS_PR_MODE=1)."
    elif [[ "$pr_mode" == 1 ]] && ! upstream_repo=$(upstream_repo_of "$work_dir"); then
      result="Upgrade refused: the upstream remote in $work_dir isn't an HTTP(S) owner/name URL."
    elif ! pkg_list=$(python3 - "$STATE_FILE" "$work_dir/pyproject.toml" <<'PYEOF'
import json, re, sys, tomllib
with open(sys.argv[1]) as state:
    packages = json.load(state).get("packages")
if not isinstance(packages, list) or not packages or any(
    not isinstance(pkg, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", pkg)
    for pkg in packages
):
    print("invalid pending package list.")
    sys.exit(1)
try:
    with open(sys.argv[2], "rb") as project:
        sources = tomllib.load(project).get("tool", {}).get("uv", {}).get("sources", {})
except (AttributeError, OSError, ValueError):
    print("could not read uv sources from pyproject.toml.")
    sys.exit(1)
allowed = {
    name for name, source in sources.items()
    if isinstance(source, dict) and "git" in source
} if isinstance(sources, dict) else set()
denied = [pkg for pkg in packages if pkg not in allowed]
if denied:
    print("packages without a git source in pyproject.toml: " + ", ".join(denied))
    sys.exit(1)
print(" ".join(packages))
PYEOF
    ); then
      result="Upgrade refused: ${pkg_list:-could not validate the pending packages.}"
    else
      # The callback was consumed. Save its decision for retries after lock contention.
      if [[ "$saved_approval" != True ]] && ! save_approval; then
        report_upgrade "Upgrade failed: could not save the approval."
        exit 0
      fi

      IFS=' ' read -r -a package_names <<< "$pkg_list"
      lock_cmd=(uv lock)
      for pkg in "${package_names[@]}"; do
        lock_cmd+=(--upgrade-package "$pkg")
      done
      printf -v manual_dir '%q' "$work_dir"
      printf -v manual 'cd %s && %s --project . && uv sync --inexact --project .' \
        "$manual_dir" "${lock_cmd[*]}"

      guard_dir="$work_dir/state"
      rc=0
      step="uv lock guard"
      if mkdir -p -- "$guard_dir" && exec 9>>"$guard_dir/uv-lock.lock"; then
        if flock -E 75 -w 600 9; then
          restore_lock=0
          [[ "$pr_mode" == 1 ]] && lock_clean "$work_dir" && restore_lock=1
          pr_args=(--repo "$work_dir")
          [[ "$pr_mode" == 1 && -n "${upstream_repo-}" ]] && pr_args+=(--upstream-repo "$upstream_repo")
          if (cd -- "$work_dir" && "${lock_cmd[@]}" --project "$work_dir") \
              >> "$LOG_FILE" 2>&1 8>&- 9>&-; then
            if [[ "$pr_mode" == 1 ]]; then
              step="uv-lock-pr open"
              if pr_output=$(UV_LOCK_HELD=1 python3 "$PROJ_ROOT/scripts/uv-lock-pr.py" \
                  "${pr_args[@]}" open 2>>"$LOG_FILE" 8>&- 9>&-); then
                result="🔧 Upgraded $pkg_list; ${pr_output%%$'\n'*}"
              else
                rc=$?
              fi
              log "uv-lock-pr output: $pr_output" || true
            else
              step="uv sync --inexact"
              if (cd -- "$work_dir" && uv sync --inexact --project "$work_dir") \
                  >> "$LOG_FILE" 2>&1 8>&- 9>&-; then
                result="🔧 Upgraded $pkg_list (uv lock + uv sync --inexact in $work_dir)"
              else
                rc=$?
              fi
            fi
          else
            rc=$?
            step="uv lock"
          fi
          # PR mode leaves the work dir as it found it: the PR carries the new lock, and a dirty clone would stop
          # the 03:00 auto-maintain run. A lock that was already dirty is someone's work and stays.
          if [[ "$restore_lock" == 1 ]] && ! git -C "$work_dir" restore --source=HEAD --staged --worktree -- uv.lock \
              >> "$LOG_FILE" 2>&1 8>&- 9>&-; then
            restore_note="Could not restore uv.lock in $work_dir; the clone is dirty."
          fi
        else
          rc=$?
          if [[ "$rc" == 75 ]]; then
            result="Upgrade busy: waiting for the uv lock timed out. Will retry next poll."
            report_upgrade "$result"
            exit 0
          fi
        fi
        exec 9>&-
      else
        rc=$?
      fi
      if (( rc != 0 )); then
        result="Upgrade failed ($step, exit $rc) — run by hand: $manual"
      fi
      [[ -z "${restore_note-}" ]] || result="$result"$'\n'"$restore_note"
    fi

    if ! rm -f -- "$STATE_FILE"; then
      result="$result"$'\n'"Could not clear the pending upgrade state."
    fi
    report_upgrade "$result"
    ;;
esac
