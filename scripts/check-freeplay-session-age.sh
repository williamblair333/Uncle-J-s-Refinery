#!/usr/bin/env bash
# check-freeplay-session-age.sh — warn when a freeplay session stays open too long.
#
# WHY THIS EXISTS
# An open game session can silently keep GPU services down for days. Report
# its age and stopped items so the user can restore them when the game is over.
#
# Detection only. This script calls only freeplay active and freeplay status.
# Usage:  check-freeplay-session-age.sh (FREEPLAY_MAX_AGE_H defaults to 24)
# Exit:   0 = inactive / younger than threshold / skipped, 1 = old or unknown age.
# Output: one line. "OLD ..." on exit 1; "OK ..." or "SKIP ..." otherwise.

set -uo pipefail

bin=${FREEPLAY_BIN:-$(command -v freeplay 2>/dev/null)}
if [[ -z "$bin" || ! -f "$bin" || ! -x "$bin" ]]; then
    printf 'SKIP freeplay-not-installed\n'
    exit 0
fi

if ! timeout 10 "$bin" active >/dev/null 2>&1; then
    printf 'OK no game session open\n'
    exit 0
fi

status=$(timeout 10 "$bin" status 2>/dev/null)
ts=$(awk '/^session open since / { sub(/^session open since /, ""); print; exit }' <<<"$status")
stopped=$(awk '$1 == "stopped" && NF > 1 { printf "%s%s", (count++ ? ", " : ""), $NF }' <<<"$status")

if [[ -z "$ts" ]] || ! start=$(date -d "$ts" +%s 2>/dev/null); then
    printf 'OLD game session open (age unknown); stopped: %s\n' "${stopped:-none}"
    exit 1
fi

threshold=${FREEPLAY_MAX_AGE_H:-24}
if [[ "$threshold" =~ ^0*([1-9][0-9]*)$ ]]; then
    threshold=${BASH_REMATCH[1]}
else
    threshold=24
fi

now=${FREEPLAY_NOW_EPOCH:-$(date +%s)}
age_h=$(( (now - start) / 3600 ))
# Check the digit count first to avoid overflowing on large thresholds.
if [[ "$age_h" != -* ]] && {
    [[ ${#age_h} -gt ${#threshold} ]] ||
    [[ ${#age_h} -eq ${#threshold} && "$age_h" -ge "$threshold" ]];
}; then
    printf 'OLD game session open %s h (since %s); stopped: %s\n' "$age_h" "$ts" "${stopped:-none}"
    exit 1
fi

printf 'OK game session open %s h (under %s h)\n' "$age_h" "$threshold"
exit 0
