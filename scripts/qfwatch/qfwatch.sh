#!/bin/bash
# Restart a long-running Claude session before its context fills up.
#
#   bash scripts/qfwatch/qfwatch.sh                      # the QF manager, as before
#   bash scripts/qfwatch/qfwatch.sh --target worker      # the QF worker, run as agent
#   bash scripts/qfwatch/qfwatch.sh --target worker 120  # a different interval, in seconds
#   bash scripts/qfwatch/qfwatch.sh --target worker --window
#        ^ opens the watcher in its own window of the target's tmux session and returns
#
# Leave it running; stop it with Ctrl-C. No sudo. Every fact about a target - tmux socket,
# window name, state file, context samples, how to start it - is in config/qfwatch.json.
# It restarts on two signals: the word "restart" in the target's state file, which the session
# writes after its own handoff, and a context sample at restart_pct or more, where it writes the
# handoff itself. A running session with no sample, or a stale one, is a fault, not a silence.
set -uo pipefail

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd -- "$HERE/../.." && pwd)
SESSION=$HERE/qfsession.py
CONFIG=${QFWATCH_CONFIG:-$ROOT/config/qfwatch.json}
TARGET=manager
WINDOW=0
ONCE=0

while [[ ${1:-} == --* ]]; do
  case $1 in
    --target) TARGET=${2:?--target needs a name}; shift 2 ;;
    --window) WINDOW=1; shift ;;
    --once)   ONCE=1; shift ;;   # one pass, no loop and no terminal needed: for tests
    --help|-h) sed -n '2,16p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "qfwatch: unknown option $1" >&2; exit 1 ;;
  esac
done

field() { python3 -I -c '
import json, sys
config = json.load(open(sys.argv[1], encoding="utf-8"))
target = config["targets"][sys.argv[2]]
print(target.get(sys.argv[3], config.get(sys.argv[3], "")))' "$CONFIG" "$TARGET" "$1"; }

EVERY=${1:-$(field poll_seconds)}
[[ $EVERY =~ ^[1-9][0-9]*$ ]] || { echo "the interval must be a number of seconds" >&2; exit 1; }

if [ "$WINDOW" = 1 ]; then
  socket=$(field tmux_socket); session=$(field tmux_session)
  args=(tmux); [ -n "$socket" ] && args+=(-S "$socket")
  "${args[@]}" new-window -d -t "$session" -n "qfwatch-$TARGET" -c "$ROOT" \
    "bash -lc 'bash \"$HERE/qfwatch.sh\" --target \"$TARGET\" $EVERY; exec bash'" || exit 1
  echo "qfwatch for the $TARGET started in window qfwatch-$TARGET of tmux session $session"
  exit 0
fi

tick() { python3 -I "$SESSION" tick --target "$TARGET"; }

if [ "$ONCE" = 1 ]; then
  tick
  exit $?
fi

[ -t 0 ] || { echo "qfwatch only starts from a terminal (use --window, or --once in a test)" >&2
              exit 1; }
LOCK=$(field lock_file)
mkdir -p -- "$(dirname -- "$LOCK")"
exec 9> "$LOCK"
flock -n 9 || { echo "qfwatch is already watching the $TARGET" >&2; exit 1; }

echo "$(date '+%F %T') watching the $TARGET every ${EVERY}s, from $CONFIG"
python3 -I "$SESSION" check-hook || echo "$(date '+%F %T') the line above means qfwatch cannot \
see this account's context level: run scripts/context_pct/install_settings.py install"
while :; do
  tick 9>&-
  sleep "$EVERY" 9>&-
done
