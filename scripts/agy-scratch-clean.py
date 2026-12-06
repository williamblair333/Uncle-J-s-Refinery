#!/usr/bin/env python3
"""Remove stale files and empty directories from agy's scratch cache."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import stat
import sys
import time

try:
    from qf_switch import is_off
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from qf_switch import is_off

ROOT = Path(os.environ.get("QF_AGY_SCRATCH_CLEAN_ROOT") or Path(__file__).resolve().parents[1])


@contextmanager
def open_directory(path, *, dir_fd=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        yield fd
    finally:
        os.close(fd)


@dataclass
class Cleanup:
    root: Path
    cutoff: float
    dry_run: bool
    files: int = 0
    bytes: int = 0
    folders: int = 0

    def clean_directory(self, directory, fd):
        """Clean a directory and return whether it is empty after the cleanup."""
        empty = True
        for name in os.listdir(fd):
            path = directory / name
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode):
                    print(f"Skipping symlink: {path}", file=sys.stderr)
                elif not path.resolve(strict=True).is_relative_to(self.root):
                    print(f"Skipping path outside scratch root: {path}", file=sys.stderr)
                elif stat.S_ISDIR(info.st_mode):
                    with open_directory(name, dir_fd=fd) as child_fd:
                        child_empty = self.clean_directory(path, child_fd)
                    # Only a folder that was already old before this run: the jail creates a
                    # job's folder at start, so a fresh empty one may be in use right now.
                    if child_empty and info.st_mtime < self.cutoff:
                        if self.dry_run:
                            print(f"Would remove folder: {path}")
                        else:
                            os.rmdir(name, dir_fd=fd)
                        self.folders += 1
                        continue
                elif stat.S_ISREG(info.st_mode) and info.st_mtime < self.cutoff:
                    if self.dry_run:
                        print(f"Would remove file: {path}")
                    else:
                        os.unlink(name, dir_fd=fd)
                    self.files += 1
                    self.bytes += info.st_size
                    continue
            except FileNotFoundError:
                continue
            except (OSError, RuntimeError) as exc:
                print(f"Skipping {path}: {exc}", file=sys.stderr)
            empty = False
        return empty

    def run(self):
        cache = self.root.parent
        try:
            with open_directory(cache) as cache_fd:
                with open_directory(self.root.name, dir_fd=cache_fd) as root_fd:
                    if self.root.resolve(strict=True) == self.root:
                        self.clean_directory(self.root, root_fd)
        except FileNotFoundError:
            pass
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                print(f"Skipping symlink or non-directory: {exc.filename}", file=sys.stderr)
            else:
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=os.environ.get("AGY_SCRATCH_DAYS", "14"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.days < 0:
        parser.error("--days must be nonnegative")
    if not args.dry_run and is_off("uncle-j-agy-scratch-clean", ROOT):
        print("switched off by state/disabled-features (uncle-j-agy-scratch-clean)")
        return 0

    cleanup = Cleanup(Path.home().resolve() / ".cache" / "agy-scratch",
                      time.time() - args.days * 86400, args.dry_run)
    cleanup.run()
    action = "Dry run (would remove): " if args.dry_run else ""
    print(f"{action}{cleanup.files} files removed, {cleanup.bytes} bytes freed, "
          f"{cleanup.folders} folders removed")


if __name__ == "__main__":
    main()
