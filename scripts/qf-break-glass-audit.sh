#!/usr/bin/env bash
# qf-break-glass-audit.sh [--seed | --install-cron]: nightly run of docs/quality-framework/break_glass_audit.py over the governed repos.
{ set +x; } 2>/dev/null   # never trace this script: the Gitea token is in the environment
#
# Telegrams William (scripts/qf-alert.sh) once for each newly flagged merge, and whenever the audit can't run or exits
# non-zero. A flagged merge (break-glass use, a protected file, or no required status at merge time) is his to look at,
# so this is a must-act alert under the QF alert rule.
#
# Each run looks back $QF_AUDIT_DAYS days (default 14), so a night the machine was off is covered by the next run. A
# finding is alerted once per repo, PR, head SHA and kind. Its key goes into the seen-list after qf-alert.sh
# prints SENT so an unsent alert is retried. --seed marks current findings as seen without alerting.
# QF_AUDIT_ACKS overrides the audit acknowledgment file.
#
# The read-only token named by drift_token is shared with qf-drift-audit.sh and qf_weekly_digest.py.
# Keep it if the drift audit is retired. It reaches Python only through GITEA_TOKEN, never argv.
#
# Env (tests only): QF_AUDIT_STATE, QF_AUDIT_CMD (audit command), QF_AUDIT_ALERT (alert command),
# QF_AUDIT_RETRY_WAITS (seconds before each retry, default "20 60").
# Exit: 0 ok (flags alerted or none), 1 failure (alerted if possible), 2 usage.
set -uo pipefail

ROOT="${QF_BREAK_GLASS_AUDIT_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
REPOS_FILE=${QF_AUDIT_REPOS_FILE:-$ROOT/config/qf-audit-repos.txt}
DAYS=${QF_AUDIT_DAYS:-14}
GITEA=${QF_AUDIT_GITEA:-https://gitea.home.arpa}
STATE=${QF_AUDIT_STATE:-$HOME/.local/state/quality-framework}
SEEN=$STATE/break-glass-audit-seen.txt
ALERT=${QF_AUDIT_ALERT:-bash $ROOT/scripts/qf-alert.sh}
AUDIT=${QF_AUDIT_CMD:-python3 -E -s $ROOT/docs/quality-framework/break_glass_audit.py}

TAG=qf-break-glass-audit
SEED=0
case "${1:-}" in
  "") ;;
  --seed) SEED=1 ;;
  --install-cron)
    # Idempotent: adds the tagged 05:40 line once, keeps every other job. Run --seed once by hand after the first
    # install, or the first night alerts every merge flagged in the last $DAYS days.
    current=$(crontab -l 2>/dev/null || true)
    if grep -q "# $TAG\$" <<<"$current"; then echo "cron line already present"; exit 0; fi
    line="40 5 * * * PATH=/usr/local/bin:/usr/bin:/bin bash $ROOT/scripts/qf-break-glass-audit.sh >> $ROOT/state/qf-break-glass-audit.log 2>&1 # $TAG"
    { [ -n "$current" ] && printf '%s\n' "$current"; printf '%s\n' "$line"; } | crontab - || exit 1
    echo "cron line added: $line"; exit 0 ;;
  *) echo "usage: qf-break-glass-audit.sh [--seed | --install-cron]" >&2; exit 2 ;;
esac
[[ "$DAYS" =~ ^[0-9]{1,3}$ ]] || { echo "QF_AUDIT_DAYS must be a number of days" >&2; exit 2; }

if [[ $SEED = 0 ]] && grep -qxF "$TAG" "$ROOT/state/disabled-features" 2>/dev/null; then
  printf 'switched off by state/disabled-features (%s)\n' "$TAG"
  exit 0
fi

ts() { date '+%F %T'; }
fail() {
  echo "$(ts) FAIL $1"
  $ALERT "QF break-glass audit FAILED: $1. Log: state/qf-break-glass-audit.log" || true
  exit 1
}

mkdir -p "$STATE" || fail "can't create $STATE"
touch "$SEEN" || fail "can't write $SEEN"
{ exec 9>"$STATE/break-glass-audit.lock"; } 2>/dev/null || fail "can't open the lock file in $STATE"
flock -n 9 || { echo "$(ts) another run holds the lock; exiting"; exit 0; }

if [ -z "${GITEA_TOKEN:-}" ]; then
  token_file=$(python3 -I -c '
import pathlib, sys, tomllib
try:
    settings = tomllib.loads(pathlib.Path(sys.argv[1]).read_text())
except FileNotFoundError:
    settings = {}
if "drift_token" in settings:
    print(pathlib.Path(settings["drift_token"]).expanduser())
' "${QF_ONBOARD_CONFIG:-$ROOT/config/qf-onboard.toml}" 2>/dev/null) || fail "invalid drift_token configuration"
  if [[ -n "$token_file" ]]; then
    [[ -f "$token_file" && -r "$token_file" ]] || fail "no Gitea token: the drift_token file is missing"
    IFS= read -r GITEA_TOKEN < "$token_file" || :
    [[ -n "${GITEA_TOKEN:-}" ]] || fail "no Gitea token: the drift_token file is empty"
  fi
fi

if [ -z "${GITEA_TOKEN:-}" ]; then
  # The store key follows $GITEA (bill's gitea.home.arpa entry answers 200 since cred-fqdn, 2026-12-18).
  proto=${GITEA%%://*}; host=${GITEA#*://}; host=${host%%/*}; host=${host##*@}
  GITEA_TOKEN=$(printf 'protocol=%s\nhost=%s\n\n' "$proto" "$host" | GIT_TERMINAL_PROMPT=0 git credential fill 2>/dev/null \
    | sed -n 's/^password=//p')
fi
[ -n "$GITEA_TOKEN" ] || fail "no Gitea token from git credential fill"
export GITEA_TOKEN GITEA_URL=$GITEA

since=$(date -d "-$DAYS days" +%F)
work=$(mktemp -d) || fail "mktemp failed"
trap 'rm -rf "$work"' EXIT
audit_owner() {
  local owner=$1 repos=$2
  shift 2
  local acks=${QF_AUDIT_ACKS:-}
  if [[ -n "$acks" ]]; then
    [[ "$acks" = /* ]] || acks="$PWD/$acks"
    set -- "$@" --acks "$acks"
  fi
  # A few seconds of Gitea or proxy downtime isn't his to act on: two retries, then the alert.
  local rc wait_s reason
  for wait_s in ${QF_AUDIT_RETRY_WAITS:-20 60} last; do
    (cd / && $AUDIT --owner "$owner" --repos "$repos" --since "$since" \
      --json "$work/$owner.json" "$@") > "$work/out.txt" 2>&1
    rc=$?
    [ "$rc" -eq 0 ] && return 0
    reason="$owner exit $rc ($(tail -n1 "$work/out.txt" | cut -c1-200))"
    [ "$wait_s" = last ] && fail "$reason"
    echo "$(ts) $reason; retrying in ${wait_s}s"
    sleep "$wait_s"
  done
}

[[ -f "$REPOS_FILE" ]] && repo_config=$(cat -- "$REPOS_FILE") || fail "can't read repo config $REPOS_FILE"
# Read and check the whole file before auditing anything. One line per owner: each owner's results land in
# $work/<owner>.json, so a second line for an owner would overwrite the first one's.
audit_owners=(); owner_repos=(); owner_globs=()
declare -A owner_line=()
line_number=0
while read -r owner repos glob; do
  ((line_number += 1))
  [[ -z "$owner" || "$owner" = \#* ]] && continue
  [[ -n "$repos" && "$owner" != */* && "$owner$repos$glob" != *\#* ]] ||
    fail "malformed repo config $REPOS_FILE at line $line_number"
  [[ -z "${owner_line[$owner]:-}" ]] ||
    fail "duplicate owner $owner in repo config $REPOS_FILE at line $line_number (first at line ${owner_line[$owner]})"
  owner_line[$owner]=$line_number
  if [[ "$owner" = bill ]]; then
    repos=${QF_AUDIT_REPOS:-$repos}
  fi
  audit_owners+=("$owner"); owner_repos+=("$repos"); owner_globs+=("$glob")
done <<< "$repo_config"
[[ ${#audit_owners[@]} -gt 0 ]] || fail "no owners in repo config $REPOS_FILE"
for i in "${!audit_owners[@]}"; do
  scoped=()
  if [[ -n "${owner_globs[$i]}" ]]; then
    scoped=(--scoped-required "${audit_owners[$i]}=${owner_globs[$i]}")
  fi
  audit_owner "${audit_owners[$i]}" "${owner_repos[$i]}" "${scoped[@]}"
done

# New keys and the alert text; the JSON and the seen-list go in as argv paths (no secrets in them).
python3 -I - "$work" "$SEEN" "${audit_owners[@]}" <<'PYCODE' || fail "couldn't read the audit's JSON"
import json, sys
from pathlib import Path

work, seen_path, *owners = sys.argv[1:]
work = Path(work)
flagged = []
for audit_owner in owners:
    flagged.extend(json.loads((work / f"{audit_owner}.json").read_text(encoding="utf-8")))
seen = set(Path(seen_path).read_text(encoding="utf-8").splitlines())
new_keys = set()
lines = []
for entry in flagged:
    label = entry["repo"]
    if entry["pr"] is not None:
        label += f"#{entry['pr']} merged {entry['merged_at']} by {entry['merged_by']}"
    for finding in entry["acknowledged"]:
        print(f"{label}: acknowledged {finding['message']}")
    messages = []
    for finding in entry["findings"]:
        key = json.dumps([entry["repo"], entry["pr"], entry["head_sha"], finding["kind"]])
        if key not in seen:
            new_keys.add(key)
            messages.append(finding["message"])
    if messages:
        lines.append(f"{label}: {', '.join(messages)}")
(work / "summary.txt").write_text(
    f"{sum(bool(entry['findings']) for entry in flagged)} report(s) with findings", encoding="utf-8",
)
(work / "new.txt").write_text("".join(key + "\n" for key in sorted(new_keys)), encoding="utf-8")
(work / "text.txt").write_text(
    f"QF break-glass audit: {len(lines)} new report(s), yours to review:\n" + "\n".join(lines),
    encoding="utf-8",
)
PYCODE

count=$(wc -l < "$work/new.txt")
if [ "$count" -eq 0 ]; then
  echo "$(ts) OK no new flags ($(cat "$work/summary.txt"))"
  exit 0
fi
if [ $SEED = 1 ]; then
  cat "$work/new.txt" >> "$SEEN" || fail "can't update $SEEN"
  echo "$(ts) SEEDED $count: $(tr '\n' ' ' < "$work/new.txt")"
  exit 0
fi
result=$($ALERT "$(cat "$work/text.txt")")
if [ "$result" = SENT ]; then
  cat "$work/new.txt" >> "$SEEN" || fail "can't update $SEEN"
  echo "$(ts) ALERTED $count: $(tr '\n' ' ' < "$work/new.txt")"
  exit 0
fi
echo "$(ts) FAIL alert not sent ($result); $count flag(s) retried next run"
exit 1
