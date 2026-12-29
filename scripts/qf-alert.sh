#!/bin/bash
# qf-alert.sh [--repeat] "<text>": send William one Telegram message through the stack's bot, and say it aloud.
{ set +x; } 2>/dev/null   # never trace this script: an inherited `bash -x` would print the token
#
# For ALERTs from Claude sessions (the quality-framework handoff rule: an ALERT goes to Telegram AND on screen).
# The script loads TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from the stack's .env itself, so the calling session never
# reads .env. The token reaches curl only as config on stdin (never argv: /proc/<pid>/cmdline is world-readable), the
# same way scripts/session-end-check.sh sends its warning; curl runs with -q (no ~/.curlrc). The chat id and text go to
# python3 through its environment (/proc/<pid>/environ is owner-only), not argv.
#
# Prints SENT or FAIL (exit 0 / 1; 2 = usage). Appends one line per call to state/qf-alert.log: time, result, HTTP code
# or curl exit code, text (newlines and tabs folded), and voice=<backend>, separated by tabs. The backend is
# `qf-voice-queued id=<id>` (the same id= appears in qf-voice's events.log, so the two logs join), spike-clip,
# `spd-say reason=<no-pw-play|clip-missing|clip-invalid>`, none, or off. The token and chat id are never printed or
# logged. A message that was sent stays SENT/exit 0 even if the log can't be written.
#
# Also speaks alerts through qf-voice. William: "always use spike": when qf-voice isn't installed, the pre-rendered
# spike clip (qf-voice's fallback_clip) plays through pw-play; spd-say is the last resort. QF_ALERT_VOICE=0 disables speech.
# Test mode defaults to silent unless QF_ALERT_VOICE=1. The qf-voice config setting mode = "off" silences it centrally.
# Quiet hours come from qf-voice's config key `quiet` (default 22-07; see quiet_now below); QF_ALERT_QUIET overrides.
# No speech in quiet hours; Telegram is still sent.
#
# --repeat: say it again every 2 minutes, up to 5 more times, until he types `qf-voice --ack-last` (William, 2026-12-29).
# Only for a call where work is stopped until he acts. Telegram still gets it once, and quiet hours still win. The script
# prints the command that stops it: the caller runs that as soon as it sees he has acted. A qf-voice without --repeat
# speaks once; the log's last field then ends with repeat=unsupported instead of repeat=on.
#
# Env (tests only): QF_ALERT_ROOT overrides the stack root; it must be under ${TMPDIR:-/tmp}, and only then is curl
# taken from PATH (a stub) instead of /usr/bin/curl. QF_ALERT_RETRY_WAIT: seconds between tries (default 2).
set -uo pipefail

CURL=/usr/bin/curl
PY=/usr/bin/python3
if [ -n "${QF_ALERT_ROOT:-}" ]; then
  case "$QF_ALERT_ROOT" in "${TMPDIR:-/tmp}"/*) ;; *) echo "FAIL: QF_ALERT_ROOT is for tests (under ${TMPDIR:-/tmp})"; exit 1 ;; esac
  ROOT=$QF_ALERT_ROOT; CURL=curl
else
  ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fi
LOG="$ROOT/state/qf-alert.log"
MAX=4000   # Telegram's limit is 4096 characters

# An argument starting with "-" is a mistyped option, not a message: `--help` once went to William (2026-12-21, q180).
repeat='' stop=''
if [ "${1:-}" = --repeat ]; then repeat=1; shift; fi
if [ $# -ne 1 ] || [ -z "$1" ] || [[ "$1" == -* ]]; then echo "usage: qf-alert.sh [--repeat] \"<text>\"" >&2; exit 2; fi
text=$1
[ "${#text}" -le $MAX ] || text="${text:0:$MAX}…"

# Quiet hours: no speech from START to END (local hours, END exclusive; wraps midnight), Telegram unchanged.
# The setting lives in qf-voice's config (`quiet = "22-07"`, "" = never): when qf-voice is installed and
# QF_ALERT_QUIET is unset, `qf-voice --quiet-now` decides (exit 0 quiet, 1 speaking; anything else falls through).
# QF_ALERT_QUIET=HH-HH still overrides it (default 22-07, William 2026-12-05); "off" or "" disables; a malformed value
# keeps the default. QF_ALERT_HOUR (tests) also uses the local rule.
quiet_now() {
  local voice rc out
  if [ -z "${QF_ALERT_QUIET+x}" ] && [ -z "${QF_ALERT_HOUR:-}" ] && voice=$(command -v qf-voice); then
    # Both the exit code and the word must agree: a crashed qf-voice (broken venv) also exits 1, with no "speaking".
    out=$(env -u TELEGRAM_BOT_TOKEN -u TELEGRAM_CHAT_ID timeout 5 "$voice" --quiet-now 2>/dev/null); rc=$?
    if [ "$rc" = 0 ] && [ "$out" = quiet ]; then return 0; fi
    if [ "$rc" = 1 ] && [ "$out" = speaking ]; then return 1; fi
  fi
  local spec=${QF_ALERT_QUIET-22-07} hour start end
  case "$spec" in off|"") return 1 ;; esac
  [[ "$spec" =~ ^([01]?[0-9]|2[0-3])-([01]?[0-9]|2[0-3])$ ]] || spec=22-07
  start=$((10#${spec%-*})); end=$((10#${spec#*-}))
  hour=$((10#${QF_ALERT_HOUR:-$(date +%H)}))
  if (( start == end )); then return 1; fi
  if (( start < end )); then (( hour >= start && hour < end )); else (( hour >= start || hour < end )); fi
}

# The spike clip qf-voice renders (its config key fallback_clip). Prints the path and succeeds when it's a regular
# file under 4 MiB that parses as a WAV; else prints clip-missing or clip-invalid and fails. No checksum: it's
# William's own file in his home (q117 threat model).
clip_check() {
  local out
  out=$(python3 -I - 2>/dev/null <<'PY'
import os, stat, sys, tomllib, wave
home = os.path.expanduser("~")
clip = os.path.join(home, ".local/share/qf-voice/fallback-alert.wav")
try:
    with open(os.environ.get("QF_VOICE_CONFIG") or os.path.join(home, ".config/qf-voice/config.toml"), "rb") as f:
        value = tomllib.load(f).get("fallback_clip")
    if isinstance(value, str) and value:
        clip = os.path.abspath(os.path.expanduser(value))
except Exception:
    pass
try:
    info = os.stat(clip)
except FileNotFoundError:
    print("clip-missing")
    sys.exit(3)
except OSError:
    print("clip-invalid")
    sys.exit(3)
if not stat.S_ISREG(info.st_mode) or info.st_size >= 4 * 1024 * 1024:
    print("clip-invalid")
    sys.exit(3)
try:
    with wave.open(clip, "rb") as w:
        if w.getnframes() <= 0 or w.getframerate() <= 0:
            raise ValueError
except Exception:
    print("clip-invalid")
    sys.exit(3)
print(clip)
PY
  ) && { printf '%s\n' "$out"; return 0; }
  printf '%s\n' "${out:-clip-invalid}"
  return 1
}

speak() {
  SPOKE=off
  [ "${QF_ALERT_VOICE:-}" != 0 ] || return
  if [ -n "${QF_ALERT_ROOT:-}" ] && [ "${QF_ALERT_VOICE:-}" != 1 ]; then return; fi
  if quiet_now 2>/dev/null; then return; fi

  local voice id player clip why=
  if voice=$(command -v qf-voice) && [ -x "$voice" ]; then
    id="$(date +%H%M%S)-$RANDOM"
    SPOKE="qf-voice-queued id=$id"
    set -- --id "$id" -- "$text"
    if [ -n "$repeat" ]; then
      # An older qf-voice refuses the flag, and nobody would hear anything.
      if [[ "$(env -u TELEGRAM_BOT_TOKEN -u TELEGRAM_CHAT_ID timeout 5 "$voice" --help 2>&1)" == *"[--repeat]"* ]]; then
        SPOKE+=" repeat=on"
        stop="qf-voice --ack $id"
        set -- --repeat "$@"
      else
        SPOKE+=" repeat=unsupported"
      fi
    fi
    set -- timeout 10 "$voice" "$@"
  else
    if ! player=$(command -v pw-play); then
      why=no-pw-play
    elif clip=$(clip_check); then
      SPOKE=spike-clip
      set -- timeout 30 "$player" "$clip"
    else
      why=$clip
      case "$why" in clip-missing|clip-invalid) ;; *) why=clip-invalid ;; esac
    fi
    if [ -n "$why" ]; then
      if voice=$(command -v spd-say); then
        SPOKE="spd-say reason=$why"
        set -- timeout 30 "$voice" -- "${text:0:300}"
      else
        SPOKE=none
        return
      fi
    fi
  fi
  env -u TELEGRAM_BOT_TOKEN -u TELEGRAM_CHAT_ID "$@" </dev/null >/dev/null 2>&1 &
}
speak </dev/null || true

log() {   # result code; never fatal
  { mkdir -p "$(dirname "$LOG")" && printf '%s\t%s\t%s\t%s\tvoice=%s\n' "$(date '+%F %T')" "$1" "$2" \
      "$(printf '%s' "$text" | tr '\n\t' '  ')" "$SPOKE" >> "$LOG"; } 2>/dev/null || true
}
tell_stop() { [ -z "$stop" ] || echo "It repeats. Stop it with: $stop"; }
fail() { echo "FAIL: $1"; tell_stop; log FAIL "${2:--}"; exit 1; }

# Only the two keys are read from .env, line by line; nothing in it is sourced or executed. The last assignment wins
# (as when a shell sources it); an `export ` prefix, CRLF endings and one pair of matching quotes are accepted.
env_get() {
  awk -v k="$1" '{ sub(/\r$/, ""); sub(/^[ \t]*export[ \t]+/, "") }
    index($0, k "=") == 1 { v = substr($0, length(k) + 2)
      if (v ~ /^".*"$/ || v ~ /^\047.*\047$/) v = substr(v, 2, length(v) - 2)
      last = v } END { if (last != "") print last }' "$ROOT/.env" 2>/dev/null
}
token=$(env_get TELEGRAM_BOT_TOKEN)
chat=$(env_get TELEGRAM_CHAT_ID)
if [ -z "$token" ] || [ -z "$chat" ]; then fail "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing in the stack .env"; fi
[[ "$token" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] || fail "TELEGRAM_BOT_TOKEN has an unexpected format"
[[ "$chat" =~ ^-?[0-9]+$ ]] || fail "TELEGRAM_CHAT_ID has an unexpected format"

body=$(QF_CHAT=$chat QF_TEXT=$text "$PY" -c 'import json, os
print(json.dumps({"chat_id": os.environ["QF_CHAT"], "text": os.environ["QF_TEXT"], "disable_web_page_preview": True}))') \
  || fail "couldn't build the request body (python3)"
# Try again only on 6 (DNS), 7 (connect) and 35 (TLS): the connection never opened, so nothing was sent. After a timeout
# Telegram may have the message, and a retry would send it twice. No retry once the script has run 6 s: callers such as
# dream-pull.sh stop it at 30 s, and one try can take 20.
for try in 1 2 3; do
  rc=0
  code=$(printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$token" \
    | "$CURL" -q -sS -o /dev/null -w '%{http_code}' --max-time 20 -X POST -K - -H 'Content-Type: application/json' \
        --data-binary @<(printf '%s' "$body") 2>/dev/null) || rc=$?
  case "$rc" in 6|7|35) ;; *) break ;; esac
  if (( try == 3 || SECONDS >= 6 )); then break; fi
  sleep "${QF_ALERT_RETRY_WAIT:-2}"
done
unset token
[ "$rc" = 0 ] || fail "curl exit $rc (6 = DNS, 7 = connect, 28 = timeout, 35/60 = TLS)" "curl-$rc"
[ "$code" = 200 ] || fail "Telegram answered HTTP $code" "$code"
echo SENT
tell_stop
log SENT "$code"
exit 0
