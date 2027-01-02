#!/usr/bin/env bash
{ set +x; } 2>/dev/null   # The Gitea token is passed through the environment.
set -uo pipefail

ROOT="${QF_DRIFT_AUDIT_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
STATE=${QF_DRIFT_STATE:-$HOME/.local/state/quality-framework}
LOG=$ROOT/state/qf-drift-audit.log
TAG=qf-drift-audit
ALERT=(bash "$ROOT/scripts/qf-alert.sh")
if [[ -n "${QF_DRIFT_ALERT:-}" ]]; then
  read -r -a ALERT <<<"$QF_DRIFT_ALERT"
fi

cron_script=$(printf '%q' "$ROOT/scripts/qf-drift-audit.sh")
cron_log=$(printf '%q' "$LOG")
cron_line="30 5 * * * PATH=/usr/local/bin:/usr/bin:/bin bash ${cron_script//%/\\%} >> ${cron_log//%/\\%} 2>&1 # $TAG"

usage() {
  echo "usage: qf-drift-audit.sh [--check | --update-baseline | --print-cron | --install-cron]"
}

if (( $# > 1 )); then usage >&2; exit 2; fi
case "${1-}" in
  "") if (( $# )); then usage >&2; exit 2; fi ;;
  --check|--update-baseline) ;;
  -h|--help) usage; exit 0 ;;
  --print-cron) printf '%s\n' "$cron_line"; exit 0 ;;
  --install-cron)
    if ! current=$(LC_ALL=C crontab -l 2>&1); then
      if [[ "$current" != "no crontab for "* ]]; then
        echo "could not read crontab" >&2
        exit 1
      fi
      current=
    fi
    if grep -q "# ${TAG}[[:space:]]*\$" <<<"$current"; then
      echo "cron line already present"
      exit 0
    fi
    { if [[ -n "$current" ]]; then printf '%s\n' "$current"; fi; printf '%s\n' "$cron_line"; } |
      crontab - || exit 1
    echo "cron line added: $cron_line"
    exit 0 ;;
  *) usage >&2; exit 2 ;;
esac

if [[ -z "${1-}" ]] && grep -qxF "$TAG" "$ROOT/state/disabled-features" 2>/dev/null; then
  printf 'switched off by state/disabled-features (%s)\n' "$TAG"
  exit 0
fi

show_report() {
  # Cron already sends stdout to the counts-only log written by Python.
  if [[ ! /dev/fd/1 -ef "$LOG" ]]; then
    printf '%s\n' "$1"
  fi
}

alert() {
  local summary prefix="QF drift audit: " suffix="… Log: state/qf-drift-audit.log"
  summary=$(head -n 5 <<<"$1")
  summary=${summary:0:$((1000 - ${#prefix} - ${#suffix}))}
  (unset GITEA_TOKEN; "${ALERT[@]}" "$prefix$summary$suffix") >/dev/null 2>&1 ||
    { echo "QF drift audit: alert delivery failed: $summary" >&2; return 1; }
}

fail() {
  mkdir -p "$ROOT/state" && printf '%s FAIL findings=0 runners_added=0 runners_removed=0 errors=1\n' \
    "$(date '+%FT%T%:z')" >> "$LOG"
  show_report "$1"
  alert "FAIL: $1"
  exit 1
}

umask 077
mkdir -p "$STATE" || fail "audit state directory unavailable" "$@"
{ exec 9>"$STATE/drift-audit.lock"; } 2>/dev/null || fail "audit lock unavailable" "$@"
flock -n -E 75 9
lock_status=$?
if (( lock_status == 75 )); then exit 0; fi
if (( lock_status != 0 )); then fail "audit lock unavailable" "$@"; fi

if [[ ! -v GITEA_TOKEN ]]; then
  token_file=$(python3 -I -c '
import pathlib, sys, tomllib
config = pathlib.Path(sys.argv[1])
settings = tomllib.loads(config.read_text()) if config.exists() else {}
print(pathlib.Path(settings["drift_token"]).expanduser() if "drift_token" in settings else "")
' "${QF_ONBOARD_CONFIG:-$ROOT/config/qf-onboard.toml}") || fail "invalid drift token configuration"
  if [[ -n "$token_file" ]]; then
    [[ -f "$token_file" && -r "$token_file" ]] || fail "drift token missing"
    IFS= read -r GITEA_TOKEN < "$token_file" || :
    [[ -n "${GITEA_TOKEN:-}" ]] || fail "drift token missing"
  fi
fi
if [[ ! -v GITEA_TOKEN ]]; then
  gitea=${QF_DRIFT_GITEA:-https://gitea.home.arpa}
  proto=${gitea%%://*}; host=${gitea#*://}; host=${host%%/*}; host=${host##*@}
  GITEA_TOKEN=$(printf 'protocol=%s\nhost=%s\n\n' "$proto" "$host" |
    GIT_TERMINAL_PROMPT=0 git credential fill 2>/dev/null | sed -n 's/^password=//p')
fi
export GITEA_TOKEN

report=$(QF_DRIFT_WRAPPER=1 python3 -E -s "$ROOT/scripts/qf_drift_audit.py" "$@")
rc=$?
if [[ -n "$report" ]]; then show_report "$report"; fi
# 0, 1 and 3 are the audit's own answers. Anything else, or findings without a word, means it died.
if (( rc != 0 && rc != 1 && rc != 3 )) || { (( rc == 1 )) && [[ -z "$report" ]]; }; then
  fail "the audit ended with exit code $rc and no answer"
fi
if (( rc == 3 )); then
  alert "FAIL: $report"
  exit 1
fi
# Nightly: one alert, however many findings are new. One settings change on many repos gave 11 calls in 8 seconds
# (2026-12-19). The findings go into the log here, because show_report leaves them out under cron.
if (( rc == 1 && $# == 0 )); then
  printf '%s\n' "$report" >> "$LOG"
  new=$(grep '^NEW: ' <<<"$report" || true)
  if [[ -n "$new" ]]; then
    total=$(wc -l <<<"$new")
    first=${new%%$'\n'*}
    first=${first#NEW: }
    (( total == 1 )) || first="$total new findings. The first: $first"
    # Not delivered: forget that these were told, so the next run names them again and not only "DRIFT persists".
    alert "$first" || rm -f "$STATE/alerted-findings.txt"
  else
    alert "$report"
  fi
fi
exit "$rc"
