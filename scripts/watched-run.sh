#!/usr/bin/env bash
# Run a command in your own terminal and keep its output and exit code, so nobody has to paste them.
#
#   watched-run.sh run ID CMD [ARGS...]                    you, in your terminal (sudo prompts work)
#   watched-run.sh wait ID [--timeout SECONDS] [--last]    the session that waits for it
#
# run:  shows the output, keeps it in DIR/ID.log, writes "<exit code> <epoch>" to DIR/ID.rc last,
#       and exits with the command's own code. The same ID can't run twice at once (exit 3).
# wait: prints the end of the log and "rc=N". Exit 0 if the command worked, 1 if it failed or was
#       killed, 124 at the deadline (default 7200 s). It waits for a NEW result; --last also takes
#       one that is already there.
# DIR is $WATCHED_RUN_DIR, default ~/.local/state/watched-run (private to you). The log keeps
# everything the command prints, so don't use this for commands that print secrets.
# Linux only (util-linux script and flock).
set -uo pipefail
umask 077

DIR="${WATCHED_RUN_DIR:-$HOME/.local/state/watched-run}"

usage() {
  sed -n '4,5s/^# *//p' "$0" >&2
  exit 2
}

write_rc() {
  local tmp
  tmp=$(mktemp "$DIR/.rc.XXXXXX") && printf '%d %d\n' "$1" "$(date +%s)" > "$tmp" && mv -f "$tmp" "$rc"
}

finish() {
  trap '' HUP INT TERM
  write_rc "$1" || echo "watched-run: could not write $rc" >&2
  echo "=== DONE $id rc=$1"
  exit "$1"
}

stopped() {
  trap '' HUP INT TERM
  kill "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null
  finish "$1"
}

do_run() {
  local cmdline
  [[ $# -gt 0 ]] || usage
  printf -v cmdline '%q ' "$@"
  exec 9>"$lock" || exit 1
  flock -n 9 || { echo "watched-run: $id is already running" >&2; exit 3; }
  rm -f "$rc"
  : > "$log"
  # A real terminal for the command; in the background so the traps run at once. %q is bash quoting.
  SHELL=/bin/bash script -qefc "$cmdline" -E never -O "$log" <&0 9>&- &
  pid=$!
  trap 'stopped 129' HUP
  trap 'stopped 130' INT
  trap 'stopped 143' TERM
  wait "$pid"
  finish $?
}

# A result counts when it is newer than the start of this wait, or with --last.
result_ready() {
  local mtime
  mtime=$(stat -c %.Y "$rc" 2>/dev/null) || return 1
  [[ $last == 1 ]] || awk -v m="$mtime" -v s="$start" 'BEGIN { exit !(m >= s) }'
}

report() {
  local code
  read -r code _ < "$rc"
  tail -n 40 "$log" 2>/dev/null
  echo "rc=$code"
  [[ $code == 0 ]] && exit 0
  exit 1
}

running() { [[ -e $lock ]] && ! flock -n "$lock" true; }

do_wait() {
  local timeout=7200 seen=0 end
  last=0
  while [[ $# -gt 0 ]]; do
    case $1 in
      --timeout) [[ ${2:-} =~ ^[0-9]+$ ]] || usage; timeout=$2; shift 2 ;;
      --last) last=1; shift ;;
      *) usage ;;
    esac
  done
  start=$(date +%s.%N)
  end=$((SECONDS + timeout))
  while :; do
    result_ready && report
    if running; then
      seen=1
    elif [[ $seen == 1 ]]; then
      # ID.rc is written before the lock is freed, so look once more before calling it killed.
      result_ready && report
      tail -n 40 "$log" 2>/dev/null
      echo "no exit code: the run was killed"
      exit 1
    fi
    (( SECONDS >= end )) && { echo "watched-run: no result for $id after $timeout s" >&2; exit 124; }
    sleep 0.3
  done
}

[[ $# -ge 2 && $2 =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || usage
sub=$1 id=$2
shift 2
log="$DIR/$id.log" rc="$DIR/$id.rc" lock="$DIR/$id.lock"
mkdir -p "$DIR" && chmod 700 "$DIR" || exit 1
case $sub in
  run) do_run "$@" ;;
  wait) do_wait "$@" ;;
  *) usage ;;
esac
