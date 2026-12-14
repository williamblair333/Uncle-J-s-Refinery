#!/bin/bash
# QF Stage 3 (item 3.5) approval service: one-time host setup. William reads this file, then runs it with sudo:
#   sudo bash /opt/proj/Uncle-J-s-Refinery/scripts/qf_approver/deploy/qf-approver-setup.sh          # set up
#   sudo bash /opt/proj/Uncle-J-s-Refinery/scripts/qf_approver/deploy/qf-approver-setup.sh --undo   # take it out
# Setup makes the qf-approver system user and the qf-approver-clients group (bill is its only member), copies
# the service code into /usr/local/lib/qf-approver (root-owned, sha256-checked against the pins below), makes
# /etc/qf-approver for the bot token and chat ID, installs and starts qf-approver.service, then prints the
# proof: bill can't open the action log, list the state folder, edit the code or read the token folder, and a
# test request round-trips through the socket. It changes nothing else.
# Undo archives the anchors and copies the action log to /home/bill/qf-drop/stage3 (checked by sha256) before it removes anything.
# It also moves ~/qf-handoff to the guarded ~/qf-handoff-archive/<time> (q80): a new chain has no approval rows for old handoff copies, so the nightly
# check_handoff would call each one "not approved". --archive-handoff does only that step (pause qf-send first).
# Output and the start/end markers go to /home/bill/.local/state/quality-framework/william-run.log.
set -euo pipefail

MODE=${1:-setup}
SRC=/opt/proj/Uncle-J-s-Refinery/scripts/qf_approver
LIB=/usr/local/lib/qf-approver
UNIT_DST=/etc/systemd/system/qf-approver.service
ETC=/etc/qf-approver
STATE=/var/lib/qf-approver
ALOG=$STATE/actions.log
SOCK=/run/qf-approver/approver.sock
CLIENT=bill
BACKUP_DIR=/home/bill/qf-drop/stage3
HANDOFF=/home/bill/qf-handoff
# Guarded like HANDOFF (config/invention-roots.txt, config/action-guard-roots.txt): archived copies may hold
# invention figures, so they never move to an unguarded path such as BACKUP_DIR (q80 r2).
HANDOFF_ARCHIVE=/home/bill/qf-handoff-archive
LOG_DIR=/home/bill/.local/state/quality-framework
LOG=$LOG_DIR/william-run.log
# sha256 pins of the reviewed files (tests/test_qf_approver_setup.py fails when one changes without a re-pin).
declare -A PIN=(
  [deploy/qf-approver.service]=5884c6ae0cb10bd7455201cc40bdb3edbd657854c90be7cfdace491864a122ff
  [telegram.py]=17cff6b49775e6caa8553ff6a73985ef6a7851510a8e9faaf7727c9d2ee3c76f
  [service.py]=463961a109160ef9baa24730943439cf1f6b57f6a77556b0f4d3f83aba637273
  [log.py]=3a826f7b5c222a1dcbb947fdaf579cda54e16d423d16e0d0d3afc1275ed09b37
  [cli.py]=00f38dc7996dc99f13db83520bbf2e72e3c2b75d374b33f372a8177e77611c23
)

# William can check the checkout before undo. Setup still verifies the staged bytes.
if [ "$MODE" = --check-pins ]; then
  cd "$SRC"
  for f in "${!PIN[@]}"; do
    printf '%s  %s\n' "${PIN[$f]}" "$f"
  done | sha256sum --check
  exit 0
fi

# q80: move the sealed handoff copies to the guarded archive, stamped like the action log they were approved in.
# Runs as bill (the owner). A same-filesystem rename keeps the 0555/0444 seal; the manifest sits beside the tree,
# written before and verified after the move.
archive_handoff() {
  [ -e "$HANDOFF" ] || { echo "no handoff copies to archive"; return 0; }
  runuser -u "$CLIENT" -- bash -euc '
    src=$1 root=$2 dst=$2/$3 manifest=$2/$3.sha256
    [ -d "$src" ] && [ ! -L "$src" ] || { echo "handoff archive: bad source"; exit 1; }
    [ ! -L "$root" ] && { [ -d "$root" ] || mkdir -m 0700 -- "$root"; } || { echo "handoff archive: bad archive root"; exit 1; }
    [ ! -e "$dst" ] && [ ! -e "$manifest" ] || { echo "handoff archive: target exists"; exit 1; }
    (cd "$src" && find . -type f -print0 | sort -z | xargs -0 -r sha256sum) > "$manifest"
    mv -T "$src" "$dst"
    (cd "$dst" && sha256sum --quiet -c "$manifest") || { echo "handoff archive differs after the move"; exit 1; }
    chmod 0400 "$manifest"
  ' bash "$HANDOFF" "$HANDOFF_ARCHIVE" "$1"
  echo "handoff copies archived to $HANDOFF_ARCHIVE/$1 (manifest beside it; guarded like ~/qf-handoff)"
}

[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
case "$MODE" in setup|--undo|--archive-handoff) ;; *) echo "usage: $0 [--undo|--check-pins|--archive-handoff]" >&2; exit 1 ;; esac

install -d -o bill -g bill -m 0700 "$LOG_DIR"
[ -e "$LOG" ] || install -o bill -g bill -m 0600 /dev/null "$LOG"
exec > >(tee -a "$LOG") 2>&1
echo "=== QF-APPROVER-SETUP mode=$MODE $(date -Is)"
# One EXIT trap does both jobs: it removes the root-owned stage folder on every exit path (an explicit `exit 1`
# doesn't fire an ERR trap) and writes the DONE marker with the real exit code.
STAGE=""
# shellcheck disable=SC2154  # rc is set inside the trap string itself
trap 'rc=$?; [ -z "$STAGE" ] || rm -rf "$STAGE"; echo "=== DONE QF-APPROVER-SETUP rc=$rc $(date -Is)"' EXIT

if [ "$MODE" = --archive-handoff ]; then
  install -d -o bill -g bill -m 0700 "$BACKUP_DIR"
  archive_handoff "$(date +%Y%m%dT%H%M%S.%N)"
  exit 0
fi

if [ "$MODE" = --undo ]; then
  systemctl disable --now qf-approver.service 2>/dev/null || true
  rm -f "$UNIT_DST"
  systemctl daemon-reload
  stamp=$(date +%Y%m%dT%H%M%S.%N)
  install -d -o bill -g bill -m 0700 "$BACKUP_DIR"
  if [ -f "$ALOG" ]; then
    copy="$BACKUP_DIR/qf-approver-actions.$stamp.log"
    install -o bill -g bill -m 0600 "$ALOG" "$copy"
    [ "$(sha256sum < "$ALOG")" = "$(sha256sum < "$copy")" ] || { echo "log copy differs; nothing removed"; exit 1; }
    echo "action log copied to $copy"
  fi
  anchors="$LOG_DIR/approver-anchors.log"
  if [ -f "$anchors" ]; then
    saved="$BACKUP_DIR/qf-approver-anchors.$stamp.log"
    runuser -u "$CLIENT" -- bash -euc '
      [ ! -L "$1" ] && [ ! -e "$2" ] || exit 1
      cp -pT "$1" "$2"
      original=$(sha256sum < "$1")
      archived=$(sha256sum < "$2")
      [ "$original" = "$archived" ] || { echo "anchor copy differs"; exit 1; }
      rm -- "$1"
    ' bash "$anchors" "$saved"
    echo "anchors archived to $saved"
  fi
  archive_handoff "$stamp"
  rm -f "$ALOG" "$ALOG.lock" "$LIB/service.py" "$LIB/log.py" "$LIB/cli.py" "$LIB/telegram.py"
  for d in "$STATE" "$LIB" "$ETC"; do
    [ -d "$d" ] || continue
    rmdir "$d" 2>/dev/null || { echo "left $d in place: it holds files this script didn't make:"; ls -la "$d"; }
  done
  getent passwd qf-approver >/dev/null && userdel qf-approver
  getent group qf-approver-clients >/dev/null && groupdel qf-approver-clients
  echo "undo complete; check: systemctl status qf-approver (should be 'could not be found'), id qf-approver (no such user)"
  exit 0
fi

# --- checks before changing anything
/usr/bin/python3 -c 'import datetime; datetime.UTC' || { echo "need python 3.11+ at /usr/bin/python3"; exit 1; }
id "$CLIENT" >/dev/null
[ ! -e "$UNIT_DST" ] || { echo "$UNIT_DST already exists; run --undo first"; exit 1; }
! getent passwd qf-approver >/dev/null || { echo "user qf-approver already exists; run --undo first"; exit 1; }
# Hash root-owned copies, not the bill-writable checkout, so the bytes installed are the bytes checked.
# The stage folder is outside every systemd unit path, so systemd never loads the staged unit; the EXIT trap
# removes it.
STAGE=$(mktemp -d /usr/local/lib/.qf-approver.XXXXXX)
for f in "${!PIN[@]}"; do
  [ -f "$SRC/$f" ] || { echo "missing $SRC/$f (is the Refinery PR merged and main pulled?)"; exit 1; }
  install -o root -g root -m 0644 "$SRC/$f" "$STAGE/$(basename "$f")"
  got=$(sha256sum "$STAGE/$(basename "$f")" | cut -d' ' -f1)
  [ "$got" = "${PIN[$f]}" ] || { echo "$f changed since review: ${got:0:12} != ${PIN[$f]:0:12}"; exit 1; }
done

# --- set up
groupadd --system qf-approver-clients
useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --user-group qf-approver
usermod -aG qf-approver-clients "$CLIENT"
install -d -o root -g root -m 0755 "$LIB"
install -o root -g root -m 0644 "$STAGE/service.py" "$STAGE/log.py" "$STAGE/cli.py" "$STAGE/telegram.py" "$LIB/"
install -d -o root -g qf-approver -m 0750 "$ETC"
# --undo keeps the bot files (a re-install shouldn't need a new bot), but it deletes the qf-approver group, so files
# left from an earlier install still carry the old gid: give them to the new group.
for f in bot-token chat-id; do
  if [ -f "$ETC/$f" ]; then chown root:qf-approver "$ETC/$f"; chmod 0640 "$ETC/$f"; echo "kept $ETC/$f from an earlier install"; fi
done
install -o root -g root -m 0644 "$STAGE/qf-approver.service" "$UNIT_DST"
rm -rf "$STAGE"; STAGE=""
systemctl daemon-reload
systemctl enable --now qf-approver.service

for _ in $(seq 20); do [ -S "$SOCK" ] && break; sleep 0.5; done
[ -S "$SOCK" ] || { echo "socket did not appear"; systemctl status --no-pager qf-approver.service; exit 1; }

# --- proof (read-only, except the one test request, which the service logs as wrapper qf-approver-setup)
echo "--- id $CLIENT"; id "$CLIENT"
echo "--- namei"; namei -l "$SOCK" "$ALOG"
fails=0
expect_denied() {  # user, test flag, path
  if runuser -u "$1" -- test "$2" "$3"; then echo "BAD: $1 has $2 on $3"; fails=1; else echo "ok: $1 lacks $2 on $3"; fi
}
expect_allowed() {
  if runuser -u "$1" -- test "$2" "$3"; then echo "ok: $1 has $2 on $3"; else echo "BAD: $1 lacks $2 on $3"; fails=1; fi
}
expect_denied "$CLIENT" -w "$ALOG"
expect_denied "$CLIENT" -r "$ALOG"
expect_denied "$CLIENT" -x "$STATE"
expect_denied "$CLIENT" -x "$ETC"
expect_denied "$CLIENT" -w "$LIB/service.py"
expect_denied "$CLIENT" -w "$LIB"
expect_allowed "$CLIENT" -w "$SOCK"
expect_allowed qf-approver -x "$ETC"
# The running service, not only the user, must hold the qf-approver group (SupplementaryGroups in the unit),
# or it can't read the bot token folder.
pid=$(systemctl show -p MainPID --value qf-approver.service)
gid=$(getent group qf-approver | cut -d: -f3)
if [ "${pid:-0}" != 0 ] && grep '^Groups:' "/proc/$pid/status" | tr -s ' \t' '\n' | grep -qx "$gid"; then
  echo "ok: the service process holds group qf-approver ($gid)"
else echo "BAD: the service process lacks group qf-approver"; fails=1; fi
if id agent >/dev/null 2>&1; then expect_denied agent -w "$SOCK"; fi
# The check William asked for: an actual open for append, not only access(2).
if runuser -u "$CLIENT" -- /usr/bin/python3 -c "open('$ALOG', 'ab')" 2>/dev/null; then
  echo "BAD: $CLIENT opened $ALOG for writing"; fails=1
else echo "ok: $CLIENT can't open $ALOG for writing"; fi
echo "--- test request as $CLIENT (publish is always blocked)"
reply=$(runuser -u "$CLIENT" -- /usr/bin/python3 -s -E -c '
import json, socket, sys
s = socket.socket(socket.AF_UNIX); s.settimeout(10); s.connect(sys.argv[1])
s.sendall(json.dumps({"op": "request", "action": "publish", "figure": "setup-proof", "invention": False,
  "item_sha256": "0" * 64, "dest": "other", "cost_usd": 0, "wrapper": "qf-approver-setup"}).encode() + b"\n")
print(s.makefile().readline().strip())' "$SOCK") || reply=""
echo "$reply"
case "$reply" in *'"ok": true'*'"decision": "blocked"'*) echo "ok: round trip";; *) echo "BAD: no blocked reply"; fails=1;; esac
echo "--- chain check (as qf-approver)"
runuser -u qf-approver -- /usr/bin/python3 -s -E "$LIB/cli.py" verify --log "$ALOG" || fails=1
systemctl is-active qf-approver.service
echo "note: open shells get the qf-approver-clients group only after a new login."
[ "$fails" = 0 ] || { echo "PROOF FAILED: run with --undo and report"; exit 1; }
echo "PROOF OK"
