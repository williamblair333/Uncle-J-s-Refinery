#!/usr/bin/env python3
"""Rotate configured state logs and expire old files in configured directories."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta
import fnmatch
import glob
import gzip
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time

try:
    from qf_switch import is_off
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from qf_switch import is_off

TAG = "qf-state-rotation"


def cron_line(root):
    # Output goes to its own log like the other QF crons, so a failed night leaves a trace.
    script, log = (shlex.quote(str(root / path)).replace("%", r"\%") for path in
                   ("scripts/rotate_state.py", "state/qf-state-rotation.log"))
    return f"50 4 * * * PATH=/usr/local/bin:/usr/bin:/bin python3 {script} >> {log} 2>&1 # {TAG}"


def install_cron(line):
    current = subprocess.run(["crontab", "-l"], capture_output=True, text=True,
                             env={**os.environ, "LC_ALL": "C"})
    if current.returncode and "no crontab for " not in current.stderr:
        raise OSError(current.stderr.strip() or "crontab -l failed")
    lines = current.stdout.splitlines(keepends=True)
    tagged = [i for i, job in enumerate(lines) if job.rstrip().endswith(f"# {TAG}")]
    if tagged:
        if [lines[i].rstrip("\n") for i in tagged] == [line]:
            print("cron line already present")
            return
        # An older form of the line: replace it in place, and keep every other job byte for byte.
        lines[tagged[0]] = line + "\n"
        for i in reversed(tagged[1:]):
            del lines[i]
        subprocess.run(["crontab", "-"], input="".join(lines), text=True, check=True)
        print(f"cron line updated: {line}")
        return
    jobs = current.stdout
    if jobs and not jobs.endswith("\n"):
        jobs += "\n"
    subprocess.run(["crontab", "-"], input=jobs + line + "\n", text=True, check=True)
    print(f"cron line added: {line}")


@contextmanager
def rotation_lock(path, check):
    if not check:
        path.parent.mkdir(exist_ok=True)
    flags = os.O_RDONLY if check else os.O_RDWR | os.O_CREAT
    try:
        fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
    except FileNotFoundError:
        if not check:
            raise
        # A first dry run must leave no lockfile behind.
        yield True
        return
    import fcntl  # here, not at the top: Windows has none, and the size report (--uncovered) needs no lock
    with os.fdopen(fd, "rb"):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def parse_rule(fields):
    if len(fields) == 4:
        kind, pattern, limit, keep = fields
        if kind in ("file", "jsonl") and re.fullmatch(r"[0-9]+[KM]?", limit) and keep.isascii() and keep.isdecimal():
            units = {"K": 1024, "M": 1024**2}
            return kind, pattern, int(limit.rstrip("KM")) * units.get(limit[-1], 1), int(keep)
        if kind == "dir" and re.fullmatch(r"[0-9]+d", limit) and keep == "-":
            return kind, pattern, int(limit[:-1]) * 86400, None
    raise ValueError("expected file|jsonl <path> <size> <keep> or dir <path> <days>d -")


# A writer that opened the feed just before the rename gets this long to finish its one line (they open, append one
# line and close: delegate/server.py, ask_agy.py, ask_local/server.py, workaround_scan.py).
RENAME_GRACE = 1.0


def _publish_gzip(source_file, archive, parent):
    """Gzip an open file into archive via a temp file; link it into place so an existing archive is never replaced."""
    with tempfile.NamedTemporaryFile(dir=parent) as temp:
        with gzip.GzipFile(filename="", mode="wb", fileobj=temp) as compressed:
            while chunk := source_file.read(1024 * 1024):
                compressed.write(chunk)
        temp.flush()
        os.fsync(temp.fileno())
        os.link(temp.name, archive)
        directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def rotating_path(source):
    return source.with_name(source.name + ".rotating")


def rename_rotate(source, archive, limit, grace=RENAME_GRACE):
    """Rotate an append-only jsonl feed by rename, so no line is lost (copytruncate drops what lands between its copy
    and its truncate). Writers that open after the rename create a fresh live file; readers also read <feed>.rotating
    while this runs."""
    rotating = rotating_path(source)
    if os.path.lexists(rotating):
        # An earlier run was cut off (this PC is often switched off). Finish that one, whatever the live feed's size, and
        # never overwrite it; the live feed's turn comes the next night. Until 2027-01-02 this only reported an error,
        # each night, and the feed kept growing.
        if not stat.S_ISREG(rotating.lstat().st_mode):
            raise RuntimeError(f"{rotating} is no regular file")
        print(f"finishing the rotation that was cut off: {rotating}")
    elif source.stat().st_size <= limit:
        return False
    else:
        os.rename(source, rotating)
        time.sleep(grace)
    with rotating.open("rb") as moved:
        _publish_gzip(moved, archive, source.parent)
    rotating.unlink()
    return True


def copytruncate(source, archive, limit):
    with source.open("r+b") as original:
        size = os.fstat(original.fileno()).st_size
        if size <= limit:
            return False
        with tempfile.NamedTemporaryFile(dir=source.parent) as temp:
            with gzip.GzipFile(filename="", mode="wb", fileobj=temp) as compressed:
                remaining = size
                while remaining:
                    chunk = original.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        break
                    compressed.write(chunk)
                    remaining -= len(chunk)
            temp.flush()
            os.fsync(temp.fileno())
            # Publish the complete archive without overwriting an existing one.
            os.link(temp.name, archive)
            directory = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        original.truncate(0)
        os.fsync(original.fileno())
    return True


class Rotation:
    def __init__(self, root, home, check, lock):
        self.root = root
        self.home = home
        self.check = check
        self.lock = lock.resolve()
        self.protected_prefixes = (
            root / "state/hook-blocks.log",
            (root / "state").resolve() / "hook-blocks.log",
            home / ".claude/state/self-work.jsonl",
            (home / ".claude/state").resolve() / "self-work.jsonl",
        )
        self.failed = False
        self.now = time.time()

    def error(self, path, exc):
        print(f"error {path}: {exc}", file=sys.stderr)
        self.failed = True

    def resolve_target(self, path, allow_jsonl=False):
        # A .jsonl feed is rotated only by a "jsonl" rule (by rename), never copytruncated by a "file" rule.
        resolved = path.resolve()
        for candidate in (path, resolved):
            if (candidate == self.lock or (candidate.name.endswith(".jsonl") and not allow_jsonl)
                    or any(candidate.parent == prefix.parent and
                           candidate.name.startswith(prefix.name)
                           for prefix in self.protected_prefixes)):
                print(f"denied {path}")
                return None
        return resolved

    def delete(self, path):
        try:
            if not self.check:
                path.unlink()
            print(f"{'would delete' if self.check else 'deleted'} {path}")
        except OSError as exc:
            self.error(path, exc)

    def expire(self, directory, age):
        cutoff = self.now - age
        for entry in sorted(directory.iterdir()):
            try:
                info = entry.lstat()
                if stat.S_ISREG(info.st_mode) and self.resolve_target(entry) and info.st_mtime < cutoff:
                    self.delete(entry)
            except (OSError, RuntimeError) as exc:
                self.error(entry, exc)

    def rotate(self, source, limit, keep, by_rename=False):
        stamp = datetime.fromtimestamp(self.now)
        day = stamp.strftime("%Y%m%d")
        archive = source.with_name(f"{source.name}.{day}.gz")
        while os.path.lexists(archive):
            archive = source.with_name(f"{source.name}.{stamp:%Y%m%d-%H%M%S}.gz")
            stamp += timedelta(seconds=1)
        pattern = re.compile(re.escape(source.name) + r"\.([0-9]{8})(?:-([0-9]{6}))?\.gz")
        archives = []
        for entry in source.parent.iterdir():
            match = pattern.fullmatch(entry.name)
            if match and stat.S_ISREG(entry.lstat().st_mode) and self.resolve_target(entry):
                archives.append((match[1], match[2] or "", entry))

        if not self.check and not (rename_rotate if by_rename else copytruncate)(source, archive, limit):
            return
        print(f"{'would rotate' if self.check else 'rotated'} {source} -> {archive}")
        match = pattern.fullmatch(archive.name)
        archives.append((match[1], match[2] or "", archive))
        for _, _, old in sorted(archives)[:max(0, len(archives) - keep)]:
            self.delete(old)

    def apply(self, kind, pattern, limit, keep):
        pattern = self.home / pattern[2:] if pattern.startswith("~/") else self.root / pattern
        matches = sorted(glob.glob(str(pattern))) if glob.has_magic(str(pattern)) else [pattern]
        for match in matches:
            try:
                path = self.resolve_target(Path(match), allow_jsonl=kind == "jsonl")
                if path is None:
                    continue
                if kind == "jsonl" and os.path.lexists(rotating_path(path)):
                    self.rotate(path, limit, keep, by_rename=True)   # finish it, even with a small live feed or none
                    continue
                try:
                    info = path.stat()
                except FileNotFoundError:
                    continue
                if kind in ("file", "jsonl") and stat.S_ISREG(info.st_mode) and info.st_size > limit:
                    self.rotate(path, limit, keep, by_rename=kind == "jsonl")
                if kind == "dir" and stat.S_ISDIR(info.st_mode):
                    self.expire(path, limit)
            except (OSError, RuntimeError) as exc:
                self.error(match, exc)

    def run(self, config):
        for lineno, line in enumerate(config.read_text(encoding="utf-8").splitlines(), 1):
            fields = line.partition("#")[0].split()
            if not fields:
                continue
            try:
                rule = parse_rule(fields)
            except ValueError as exc:
                self.error(f"{config}:{lineno}", exc)
                continue
            self.apply(*rule)
        return int(self.failed)


BIG_FILE = 1024**2
BIG_FOLDER = 50 * 1024**2
ARCHIVE = r"\.[0-9]{8}(?:-[0-9]{6})?\.gz|\.rotating"


def uncovered(root, home, config):
    """Big files and folders under state/ and ~/.claude/state that no rule rotates and no exemption names.

    The tests see the names the code spells out. This looks at what is on the disk, so it also finds a log whose
    name is built at run time. Returns (findings as (bytes, path), errors). It changes nothing.
    """
    def absolute(pattern):
        return str(home / pattern[2:] if pattern.startswith("~/") else root / pattern)

    rules, exempt, errors = [], [], []
    for line in config.read_text(encoding="utf-8").splitlines():
        if match := re.fullmatch(r"#\s*exempt\s+(\S+):\s*\S.*", line.strip()):
            exempt.append((absolute(match[1]), match[1].endswith("/")))
        elif fields := line.partition("#")[0].split():
            try:
                kind, pattern, _, _ = parse_rule(fields)
            except ValueError:
                continue  # the nightly run reports a bad line; what it meant to cover shows up here
            rules.append((kind, absolute(pattern)))

    def is_exempt(path, folder):
        # "name/" exempts a folder; "name" exempts a file and what its writer rotates it to (name.1, name.20261225).
        if folder:
            return any(whole and fnmatch.fnmatchcase(path, pattern) for pattern, whole in exempt)
        return any(fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(path, pattern + ".*")
                   for pattern, _ in exempt)

    def is_ruled(path):
        stem = re.sub(f"(?:{ARCHIVE})$", "", path)
        for kind, pattern in rules:
            target = os.path.dirname(path) if kind == "dir" else stem
            # The rotation's own glob never lets * cross a "/", so a rule doesn't cover deeper folders.
            if target.count("/") == pattern.count("/") and fnmatch.fnmatchcase(target, pattern):
                return True
        return False

    found = []
    for top in (root / "state", home / ".claude/state"):
        totals = {}
        if not top.is_dir():
            continue
        for folder, subfolders, names in os.walk(top, onerror=errors.append):
            subfolders[:] = [name for name in subfolders if not is_exempt(os.path.join(folder, name), True)]
            for name in names:
                path = os.path.join(folder, name)
                try:
                    info = os.lstat(path)
                except FileNotFoundError:
                    continue  # rotated or deleted since the listing
                except OSError as exc:
                    errors.append(exc)
                    continue
                if not stat.S_ISREG(info.st_mode) or is_ruled(path) or is_exempt(path, False):
                    continue
                if info.st_size > BIG_FILE:
                    found.append((info.st_size, path))
                elif folder != str(top):
                    first = top / Path(folder).relative_to(top).parts[0]
                    totals[first] = totals.get(first, 0) + info.st_size
        found += [(size, f"{path}/") for path, size in totals.items() if size > BIG_FOLDER]
    return sorted(found, reverse=True), errors


def print_uncovered(root, home, config):
    found, errors = uncovered(root, home, config)
    for size, path in found:
        print(f"{size / 1024**2:.1f} MB {path if path.isprintable() else ascii(path)}")
    for exc in errors:
        print(f"error: {exc}", file=sys.stderr)
    return int(bool(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="preview changes")
    modes.add_argument("--print-cron", action="store_true", help="print the daily cron entry")
    modes.add_argument("--install-cron", action="store_true", help="add the daily cron entry once")
    modes.add_argument("--uncovered", action="store_true",
                       help="list big files and folders that no rule or exemption covers; changes nothing")
    args = parser.parse_args()
    try:
        root = Path(os.environ.get("QF_ROT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
        if args.print_cron:
            print(cron_line(root))
        elif args.install_cron:
            install_cron(cron_line(root))
        elif not (args.check or args.uncovered) and is_off(TAG, root):
            print(f"switched off by state/disabled-features ({TAG})")
        else:
            home = Path(os.environ.get("QF_ROT_HOME") or Path.home()).resolve()
            config = Path(os.environ.get("QF_ROT_CONFIG") or root / "config/state-rotation.txt")
            if args.uncovered:
                return print_uncovered(root, home, config)
            lock = root / "state/.rotate.lock"
            with rotation_lock(lock, args.check) as acquired:
                if acquired:
                    return Rotation(root, home, args.check, lock).run(config)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
