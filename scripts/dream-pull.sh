#!/usr/bin/env bash
# Pull the nightly dreaming artifacts as data from the uj-notify account.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" || exit 1
case "$#:${1:-}" in
  0:) ;;
  1:--install-cron)
    exec python3 -I - "$ROOT" <<'INSTALL_CRON_PY'
import os
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def crontab(argument, data=None):
    command = ["crontab", argument]
    try:
        return subprocess.run(
            command, input=data, capture_output=True,
            env={**os.environ, "LC_ALL": "C"},
        )
    except OSError as exc:
        return subprocess.CompletedProcess(command, 1, b"", os.fsencode(str(exc)))


def report_error(operation, result):
    print(f"dream-pull: {operation} (exit {result.returncode})", file=sys.stderr)
    if result.stderr:
        print(os.fsdecode(result.stderr).rstrip("\n"), file=sys.stderr)


root = Path(sys.argv[1])
listing = crontab("-l")
if listing.returncode == 0:
    current = listing.stdout
elif listing.returncode == 1 and listing.stderr.startswith(b"no crontab for "):
    current = b""
else:
    report_error("could not read crontab", listing)
    sys.exit(1)

if any(line.endswith(b"# dream-pull") for line in current.split(b"\n")):
    print("cron line already present")
    sys.exit(0)

script = shlex.quote(str(root / "scripts/dream-pull.sh")).replace("%", r"\%")
line = f"30 9 * * * PATH=/usr/local/bin:/usr/bin:/bin timeout 300 bash {script} # dream-pull"
separator = b"\n" if current and not current.endswith(b"\n") else b""
expected = current + separator + os.fsencode(line) + b"\n"

stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
backup = root / "state" / f"crontab-backup-{stamp}.txt"
previous_umask = os.umask(0o077)
try:
    backup.parent.mkdir(exist_ok=True)
    with backup.open("xb") as file:
        file.write(current)
except OSError as exc:
    sys.exit(f"dream-pull: could not back up crontab: {exc}")
finally:
    os.umask(previous_umask)

write = crontab("-", expected)
if write.returncode != 0:
    report_error("could not install crontab", write)
    sys.exit(1)

verified = crontab("-l")
if verified.returncode == 0 and verified.stdout == expected:
    print(f"cron line added: {line}")
    sys.exit(0)

if verified.returncode != 0:
    report_error("could not re-read crontab after installation", verified)
else:
    print("dream-pull: crontab verification failed: installed table differs", file=sys.stderr)

restored = crontab(str(backup))
if restored.returncode != 0:
    report_error(f"ERROR: crontab restore failed; backup is at {backup}", restored)
    sys.exit(2)
sys.exit(f"dream-pull: restored the original crontab from {backup}")
INSTALL_CRON_PY
    ;;
  *) echo "usage: dream-pull.sh [--install-cron]" >&2; exit 2 ;;
esac

exec python3 -I - "$ROOT" <<'PY'
import fcntl
import os
import pwd
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

root = Path(sys.argv[1])
state = root / "state"
env = os.environ
home = Path(env["HOME"])
src_home = Path(env.get("DREAM_PULL_SRC_HOME", "/var/lib/uj-notify"))
src_state = Path(env.get("DREAM_PULL_SRC_STATE", "/var/lib/uj-notify/state"))
out_dir = Path(env.get("DREAM_PULL_OUT_DIR", home / ".claude/dreaming-output"))
memweave = Path(env.get("DREAM_PULL_MEMWEAVE", home / ".uncle-j-memory/memory"))
pending = Path(env.get("DREAM_PULL_PENDING", state / "dream-pending-review"))
dream_name = re.compile(r"dream-[0-9]{4}-[0-9]{2}-[0-9]{2}\.md")
held_name = re.compile(r"held-[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{4}\.md")
dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
# Ancestors are only walked through, never listed. bill has search (--x) but not read
# on /var/lib/uj-notify and its state/ by design, and O_RDONLY needs read; O_PATH
# needs only search. O_NOFOLLOW with O_DIRECTORY still refuses a symlinked component.
ancestor_flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
file_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
# The source folder keeps every old note, one more a day, so this has to leave years of room.
max_entries = 5000
max_run_bytes = 8 * 1024 * 1024


def open_directory(path):
    # Pin each directory before looking up the next component.
    path = path.absolute()
    fd = os.open(path.anchor, ancestor_flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, ancestor_flags, dir_fd=fd)
            os.close(fd)
            fd = child
    except OSError:
        os.close(fd)
        raise
    return fd


def check_source(info, uid, now):
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("expected a regular file")
    if info.st_uid != uid:
        raise ValueError("unexpected file owner")
    if info.st_nlink != 1:
        raise ValueError("expected exactly one hard link")
    if info.st_mtime > now + 300:
        raise ValueError("mtime is more than 5 minutes in the future")


def read_source(directory, name, limit, uid, now):
    check_source(os.stat(name, dir_fd=directory, follow_symlinks=False), uid, now)
    with os.fdopen(os.open(name, file_flags, dir_fd=directory), "rb") as source:
        info = os.fstat(source.fileno())
        check_source(info, uid, now)
        if info.st_size > limit:
            raise ValueError(f"exceeds {limit} bytes")
        data = source.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"exceeds {limit} bytes")
        check_source(os.fstat(source.fileno()), uid, now)
        if b"\0" in data:
            raise ValueError("contains NUL bytes")
        data.decode("utf-8")
        return data, info.st_mtime_ns


def copy_if_changed(destination, data, budget, now):
    try:
        existing = destination.lstat()
        if stat.S_ISREG(existing.st_mode) and existing.st_size == len(data):
            with os.fdopen(os.open(destination, file_flags), "rb") as current:
                if current.read(len(data) + 1) == data:
                    return False
        if now - existing.st_mtime > 2 * 86400:
            raise ValueError("destination is older than 2 days and differs")
    except FileNotFoundError:
        pass

    if budget["files"] == 0:
        raise ValueError("per-run file limit reached")
    if len(data) > budget["bytes"]:
        raise ValueError("per-run byte limit reached")
    destination.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(destination, data)
    budget["files"] -= 1
    budget["bytes"] -= len(data)
    return True


def atomic_write(destination, data, mtime_ns=None):
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            temp.write(data)
            temp.close()
            if mtime_ns is not None:
                os.utime(temp_path, ns=(mtime_ns, mtime_ns))
            os.replace(temp_path, destination)
        finally:
            temp_path.unlink(missing_ok=True)


def advance_last_run(mtime_ns):
    # healthcheck.sh reads stat -c %Y, while dream.sh reads the UTC text.
    path = state / "dreaming-last-run.txt"
    stamp = datetime.fromtimestamp(mtime_ns // 10**9, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        if path.stat().st_mtime_ns >= mtime_ns or path.read_text().strip() > stamp:
            return
    except FileNotFoundError:
        pass
    atomic_write(path, (stamp + "\n").encode(), mtime_ns)


def alert(message, notes):
    command = env.get("DREAM_PULL_ALERT")
    try:
        argv = shlex.split(command) if command else ["bash", str(root / "scripts/qf-alert.sh")]
        if not argv:
            raise ValueError("empty alert command")
        # Telegram only: nothing here needs William at once, so it isn't spoken.
        subprocess.run([*argv, message], check=True, stdin=subprocess.DEVNULL, timeout=30,
                       env={**os.environ, "QF_ALERT_VOICE": "0"})
    except (OSError, ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        notes.append(f"alert failed: {exc}")


def source_names(directory, parent, uid):
    info = os.fstat(directory)
    if info.st_uid != uid:
        raise ValueError("unexpected source directory owner")
    if info.st_dev != os.fstat(parent).st_dev:
        raise ValueError("source directory is on a different device")
    names = []
    with os.scandir(directory) as entries:
        for entry in entries:
            if len(names) == max_entries:
                raise ValueError(f"source directory exceeds {max_entries} entries")
            names.append(entry.name)
    return sorted(names)


def name_timestamp(name, pattern, now):
    if not pattern.fullmatch(name):
        raise ValueError("unexpected filename")
    if pattern is dream_name:
        stamp = datetime.strptime(name[6:-3], "%Y-%m-%d")
        age = (now.date() - stamp.date()).days
        window = 3
    else:
        stamp = datetime.strptime(name[5:-3], "%Y-%m-%dT%H%M")
        age = now.timestamp() - stamp.timestamp()
        window = 3 * 86400
    if age > window:
        return None
    if age < 0:
        raise ValueError("filename date is outside the last 3 days")
    return stamp.timestamp()


def pull(path, pattern, destinations, limit, uid, now, budget, notes):
    copied = 0
    refused = 0
    skipped = 0
    newest = None
    latest_run = None
    copy_failed = False
    parent = directory = None
    now_seconds = now.timestamp()
    try:
        parent = open_directory(path.parent)
        directory = os.open(path.name, dir_flags, dir_fd=parent)
        names = source_names(directory, parent, uid)
        for name in names:
            try:
                stamp = name_timestamp(name, pattern, now)
                if stamp is None:
                    skipped += 1
                    continue
                data, mtime_ns = read_source(directory, name, limit, uid, now_seconds)
            except (OSError, ValueError, OverflowError) as exc:
                notes.append(f"refused {name!r}: {exc}")
                refused += 1
                continue

            newest = stamp if newest is None else max(newest, stamp)
            entry_refused = False
            for destination in destinations:
                target = destination / name
                try:
                    copied += copy_if_changed(target, data, budget, now_seconds)
                except ValueError as exc:
                    notes.append(f"refused {str(target)!r}: {exc}")
                    entry_refused = True
                except OSError as exc:
                    notes.append(f"copy failed for {str(target)!r}: {exc}")
                    entry_refused = copy_failed = True
            refused += entry_refused
            if pattern is dream_name and not entry_refused:
                if (now.date() - datetime.fromtimestamp(stamp).date()).days <= 1:
                    latest_run = mtime_ns if latest_run is None else max(latest_run, mtime_ns)
    except (OSError, ValueError) as exc:
        if directory is not None or not isinstance(exc, FileNotFoundError):
            notes.append(f"refused source directory {str(path)!r}: {exc}")
            refused += 1
    finally:
        if directory is not None:
            os.close(directory)
        if parent is not None:
            os.close(parent)
    if latest_run is not None:
        advance_last_run(latest_run)
    return copied, refused, newest, copy_failed, skipped


def run(notes):
    disabled = state / "disabled-features"
    if disabled.is_file() and "dream-pull" in disabled.read_text().splitlines():
        notes.append("disabled")
        return 0

    uid_override = env.get("DREAM_PULL_SRC_UID")
    try:
        uid = pwd.getpwnam("uj-notify").pw_uid if uid_override is None else int(uid_override)
        if uid < 0 or (uid_override is None and uid == os.getuid()):
            raise ValueError("invalid source UID")
    except (KeyError, ValueError) as exc:
        notes.append(f"cannot determine source UID: {exc}")
        alert("dream-pull: cannot determine source UID; see state/dream-pull.log", notes)
        return 1

    limit = min(int(env.get("DREAM_PULL_MAX_BYTES", "1048576")), max_run_bytes)
    max_files = int(env.get("DREAM_PULL_MAX_FILES", "20"))
    stale_hours = int(env.get("DREAM_PULL_STALE_HOURS", "26"))
    if min(limit, max_files, stale_hours) < 0:
        raise ValueError("byte limit, file limit, and stale hours must be nonnegative integers")

    now = datetime.now()
    budget = {"files": max_files, "bytes": max_run_bytes}
    dreams, dream_refused, newest, dream_failed, dream_skipped = pull(
        src_home / ".claude/dreaming-output", dream_name, (out_dir, memweave),
        limit, uid, now, budget, notes,
    )
    held, held_refused, _, held_failed, held_skipped = pull(
        src_state / "dream-pending-review", held_name, (pending,),
        limit, uid, now, budget, notes,
    )
    notes.insert(0, f"copied={dreams + held}")
    skipped = dream_skipped + held_skipped
    if skipped:
        notes.append(f"skipped {skipped} old notes")
    refused = dream_refused + held_refused
    if refused:
        alert(f"dream-pull: refused {refused} entries; see state/dream-pull.log", notes)
    if newest is None or now.timestamp() - newest > stale_hours * 3600:
        message = "dream output missing or stale"
        notes.append(message)
        stamp = state / "dream-pull-stale-date"
        today = now.date().isoformat()
        if not stamp.exists() or stamp.read_text().strip() != today:
            stamp.write_text(today + "\n")
            alert(message, notes)
        return 1
    return int(dream_failed or held_failed)


state.mkdir(parents=True, exist_ok=True)
with (state / "dream-pull.log").open("a", encoding="utf-8", errors="backslashreplace") as log:
    try:
        fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"{datetime.now():%F %T} lock held; skipping run", file=log)
        sys.exit(0)
    notes = []
    try:
        status = run(notes)
    except (OSError, ValueError, OverflowError) as exc:
        notes.append(f"failed: {exc}")
        status = 1
    summary = " | ".join(notes).replace("\n", r"\n").replace("\r", r"\r")
    print(f"{datetime.now():%F %T} {summary}", file=log)
sys.exit(status)
PY
