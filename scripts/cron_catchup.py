#!/usr/bin/env python3
"""Run the cron jobs that came due while this machine was off.

Cron skips any job whose time passes while the machine is down, and this box is shut
down most nights, so the 01:00-04:15 jobs rarely fire. At boot (an @reboot cron entry)
this reads the downtime gap from the journal (the previous boot's last entry to this
boot's first) and runs, once each and in schedule order, every crontab job that came
due inside it.

Only jobs with a fixed minute and hour (and * for day of month and month) count;
*/N and hourly jobs catch up on their own. A job runs with its exact crontab command,
so its own log redirect applies. Suspend is not a shutdown: the journal shows no gap
for it, so jobs missed while suspended are not caught up.

Jobs that run an agent inside a git repo (IDLE_REPO_JOBS) run only when that repo is
clean and on main, so a catch-up at boot never commits into a session already open
there; otherwise they are deferred to their next normal run.

A state file records the boot already caught up, so a second run in the same boot
does nothing.

Running as agent:
    The `agent` user cannot read the system journal, so use `--gap-source heartbeat`
    with a periodic `--touch-heartbeat` cron entry and `--state-dir` in `$HOME`:

    @reboot sleep 300 && python3 <runner>/scripts/cron_catchup.py --gap-source heartbeat --heartbeat-dir <HOME>/.local/state/cron-catchup/heartbeat --state-dir <HOME>/.local/state/cron-catchup >> <HOME>/.local/state/cron-catchup.log 2>&1
    */5 * * * * python3 <runner>/scripts/cron_catchup.py --touch-heartbeat --heartbeat-dir <HOME>/.local/state/cron-catchup/heartbeat

    Heartbeats are per boot (alive-<boot_id>), so ticks after this boot never hide the gap.

Usage:
    python3 scripts/cron_catchup.py            # catch up for this boot
    python3 scripts/cron_catchup.py --dry-run  # print what would run
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

try:
    from qf_switch import is_off
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from qf_switch import is_off

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "cron-catchup.json"
LOCK = ROOT / "state" / "cron-catchup.lock"
JOB_TIMEOUT_S = 2 * 3600
# auto-maintain runs `claude -p` in the repo and commits; never under an open session.
IDLE_REPO_JOBS = {"uncle-j-auto-maintain": ROOT}
JOB_LOCKS = {
    "uncle-j-auto-maintain": lambda root: root / "state" / "uv-lock.lock",
    "uncle-j-repo-scout": lambda root: root / "state" / "scout-run.lock",
}
DEFAULT_HEARTBEAT_DIR = Path.home() / ".local/state/cron-catchup/heartbeat"


@dataclass
class Job:
    name: str
    minutes: Tuple[int, ...]
    hours: Tuple[int, ...]
    dows: Optional[Tuple[int, ...]]  # cron numbering, 0 = Sunday; None = every day
    command: str


def _ints(field: str, lo: int, hi: int) -> Optional[Tuple[int, ...]]:
    """'5' or '1,30' -> ints in range; anything else (*, */N, ranges) -> None."""
    try:
        vals = tuple(int(v) for v in field.split(","))
    except ValueError:
        return None
    return vals if all(lo <= v <= hi for v in vals) else None


def parse_crontab(text: str) -> List[Job]:
    """Fixed-time jobs from crontab text. The name is the '# marker' line above the
    entry, else a trailing '# marker', else the start of the command."""
    jobs: List[Job] = []
    marker = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            marker = ""
            continue
        if line.startswith("#"):
            marker = line.lstrip("#").strip()
            continue
        parts = line.split(None, 5)
        name, marker = marker, ""
        if len(parts) < 6 or "=" in parts[0] or line.startswith("@"):
            continue  # env assignment, @reboot and friends
        minute, hour, dom, month, dow, command = parts
        minutes, hours = _ints(minute, 0, 59), _ints(hour, 0, 23)
        if minutes is None or hours is None or dom != "*" or month != "*":
            continue
        if dow == "*":
            dows = None
        else:
            dows = _ints(dow, 0, 7)
            if dows is None:
                continue
            dows = tuple(sorted({d % 7 for d in dows}))
        if not name and " # " in command:
            name = command.rsplit(" # ", 1)[1].strip()
        jobs.append(Job(name or command[:60], minutes, hours, dows, command))
    return jobs


def due_in(job: Job, start: datetime, end: datetime) -> Optional[datetime]:
    """Latest time in (start, end] the job was scheduled for, or None."""
    latest = None
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= end:
        if job.dows is None or (day.weekday() + 1) % 7 in job.dows:
            for h in job.hours:
                for m in job.minutes:
                    t = day.replace(hour=h, minute=m)
                    if start < t <= end and (latest is None or t > latest):
                        latest = t
        day += timedelta(days=1)
    return latest


def missed_jobs(jobs: Sequence[Job], start: datetime, end: datetime) -> List[Tuple[datetime, Job]]:
    """Jobs due in the gap: runner-update first, then oldest due time first."""
    hits = [(t, j) for j in jobs if (t := due_in(j, start, end)) is not None]
    return sorted(hits, key=lambda h: (0 if h[1].name.endswith("runner-update") else 1, h[0]))


def read_boot_time() -> datetime:
    """Kernel boot time as a local datetime, from /proc/stat btime."""
    stat_path = Path("/", "proc", "stat")
    for line in stat_path.read_text().splitlines():
        if line.startswith("btime "):
            return datetime.fromtimestamp(int(line.split()[1]))
    raise RuntimeError(f"btime not found in {stat_path}")


def read_boot_id() -> str:
    """Current kernel boot_id from procfs."""
    return Path("/", "proc", "sys", "kernel", "random", "boot_id").read_text().strip()


def last_heartbeat_before_boot(
    heartbeat_dir: Path,
    boot_id: str,
    boot_time: Optional[datetime] = None,
) -> Optional[datetime]:
    """Newest mtime among alive-* files in heartbeat_dir excluding boot_id, or None."""
    if not heartbeat_dir.is_dir():
        return None
    current_name = f"alive-{boot_id}"
    cutoff = boot_time.timestamp() if boot_time is not None else None
    newest: Optional[float] = None
    for path in heartbeat_dir.glob("alive-*"):
        if path.name == current_name or not path.is_file():
            continue
        try:
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            continue
        if cutoff is not None and mtime >= cutoff:
            continue
        if newest is None or mtime > newest:
            newest = mtime
    return datetime.fromtimestamp(newest) if newest is not None else None


def _gap_nonpositive(start_ts: float, end_ts: float) -> bool:
    """True when the downtime gap has zero or negative duration."""
    return start_ts >= end_ts


def _job_lock_held(lock_path: Path) -> Optional[str]:
    """Reason lock_path cannot be acquired (held or unreadable), or None if free/missing."""
    try:
        fd = os.open(lock_path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"cannot probe lock ({exc})"
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "its lock is held"
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


def downtime_gap() -> Tuple[str, datetime, datetime]:
    """(this boot id, previous boot's last journal entry, this boot's first)."""
    out = subprocess.run(["journalctl", "--list-boots", "-o", "json"],
                         capture_output=True, text=True, check=True).stdout
    boots = sorted(json.loads(out), key=lambda b: b["index"])
    if len(boots) < 2:
        raise RuntimeError("journal holds fewer than two boots")
    prev, cur = boots[-2], boots[-1]
    ts = lambda us: datetime.fromtimestamp(us / 1_000_000)
    return cur["boot_id"], ts(prev["last_entry"]), ts(cur["first_entry"])


def repo_busy(repo: Path) -> Optional[str]:
    """Why an agent shouldn't commit in repo right now, or None if it's clean on main."""
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a],
                                    capture_output=True, text=True).stdout.strip()
    branch = git("branch", "--show-current")
    if branch != "main":
        return f"on branch {branch or '(detached)'}"
    if git("status", "--porcelain", "--untracked-files=no"):
        return "uncommitted changes"
    return None


def read_state(state_path: Optional[Path] = None) -> dict:
    path = STATE if state_path is None else state_path
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def write_state(data: dict, state_path: Optional[Path] = None) -> None:
    path = STATE if state_path is None else state_path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def read_crontab() -> str:
    return subprocess.run(["crontab", "-l"], capture_output=True, text=True, check=True).stdout


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="print what would run, run nothing")
    ap.add_argument("--gap-source", choices=("journal", "heartbeat"), default="journal",
                    help="how to determine the downtime gap (default: journal)")
    ap.add_argument("--heartbeat-dir", type=Path, default=DEFAULT_HEARTBEAT_DIR,
                    help=f"heartbeat directory path (default: {DEFAULT_HEARTBEAT_DIR})")
    ap.add_argument("--touch-heartbeat", action="store_true",
                    help="touch this boot's heartbeat file, keep at most 5, and exit")
    ap.add_argument("--state-dir", type=Path, default=None,
                    help="directory for state json and lock file (default: ROOT/state)")
    args = ap.parse_args(argv)
    stamp = lambda: datetime.now().strftime("%F %T")

    if args.touch_heartbeat:
        args.heartbeat_dir.mkdir(parents=True, exist_ok=True)
        current_name = f"alive-{read_boot_id()}"
        (args.heartbeat_dir / current_name).touch()
        others: List[Tuple[int, Path]] = []
        for p in args.heartbeat_dir.glob("alive-*"):
            if p.name == current_name or not p.is_file():
                continue
            try:
                others.append((p.stat().st_mtime_ns, p))
            except FileNotFoundError:
                continue
        others.sort(key=lambda item: item[0], reverse=True)
        for _, old in others[4:]:
            old.unlink(missing_ok=True)
        return 0

    if not args.dry_run and is_off("uncle-j-cron-catchup", ROOT):
        print("switched off by state/disabled-features (uncle-j-cron-catchup)", flush=True)
        return 0

    state_path = (args.state_dir / "cron-catchup.json") if args.state_dir is not None else STATE
    lock_path = (args.state_dir / "cron-catchup.lock") if args.state_dir is not None else LOCK

    if args.gap_source == "heartbeat":
        boot_id = read_boot_id()
        end = read_boot_time()
        start = last_heartbeat_before_boot(args.heartbeat_dir, boot_id, end)
        if start is None:
            print(f"[{stamp()}] no heartbeat from an earlier boot ({args.heartbeat_dir}); refusing catch-up", flush=True)
            return 0
        if _gap_nonpositive(start.timestamp(), end.timestamp()):
            print(f"[{stamp()}] heartbeat ({start:%F %T}) is not earlier than boot ({end:%F %T}); refusing catch-up", flush=True)
            return 0
    else:
        boot_id, start, end = downtime_gap()

    print(f"[{stamp()}] down {start:%F %T} -> {end:%F %T}", flush=True)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another catch-up is running; exiting", flush=True)
            return 0
        prev_state = read_state(state_path)
        ran: List[str] = []
        deferred: List[str] = []
        skipped: List[str] = []
        failed: List[str] = []
        done: List[str] = []
        if not args.dry_run and prev_state.get("boot_id") == boot_id:
            if prev_state.get("complete", True):
                print("already caught up for this boot", flush=True)
                return 0
            ran = list(prev_state.get("ran", []))
            deferred = list(prev_state.get("deferred", []))
            skipped = list(prev_state.get("skipped", []))
            failed = list(prev_state.get("failed", []))
            done = list(prev_state.get("done", []))

        def save_state(complete: bool) -> None:
            if not args.dry_run:
                write_state({
                    "boot_id": boot_id,
                    "at": stamp(),
                    "ran": ran,
                    "deferred": deferred,
                    "skipped": skipped,
                    "failed": failed,
                    "done": done,
                    "complete": complete,
                }, state_path)

        todo = missed_jobs(parse_crontab(read_crontab()), start, end)
        if not todo:
            print("nothing missed", flush=True)
        for due, job in todo:
            if job.name in done:
                print(f"skip {job.name}: already ran this boot", flush=True)
                continue
            if is_off(job.name, ROOT):
                print(f"skip {job.name} (due {due:%F %H:%M}): disabled in state/disabled-features", flush=True)
                continue
            busy = repo_busy(IDLE_REPO_JOBS[job.name]) if job.name in IDLE_REPO_JOBS else None
            if busy:
                print(f"defer {job.name} (due {due:%F %H:%M}): repo {busy}", flush=True)
                deferred.append(job.name)
                done.append(job.name)
                save_state(False)
                continue
            job_lock = JOB_LOCKS[job.name](ROOT) if job.name in JOB_LOCKS else None
            lock_reason = _job_lock_held(job_lock) if job_lock is not None else None
            if lock_reason is not None:
                print(f"skip {job.name} (due {due:%F %H:%M}): {lock_reason}", flush=True)
                skipped.append(job.name)
                done.append(job.name)
                save_state(False)
                continue
            if args.dry_run:
                print(f"would run {job.name} (due {due:%F %H:%M})", flush=True)
                continue
            print(f"[{stamp()}] run {job.name} (due {due:%F %H:%M})", flush=True)
            try:
                rc = subprocess.run(["/bin/sh", "-c", job.command], timeout=JOB_TIMEOUT_S).returncode
            except subprocess.TimeoutExpired:
                rc = "timeout"
            print(f"[{stamp()}] {job.name} exit {rc}", flush=True)
            (failed if rc != 0 else ran).append(job.name)
            done.append(job.name)
            save_state(False)
        save_state(True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
