#!/usr/bin/env python3
"""Run every test pytest finds, a few pytest processes at a time.

One serial run took 17 to 18 minutes in CI on 2027-01-01 (311 files, the slowest about 95 s), and each merge starts two.
pytest itself names the files first, so a file that can't load fails the run and none is left out.
A file always runs whole in one process, so tests that share a container or a port in a file don't meet.
Each process gets its own temp folder, gone when it ends; a failed one's stays until the next run_suite starts.

Usage: run_suite.py [-j N] [DIR]     from the repo's root; N pytest processes at once (default 3: CI shares a desktop PC)
Exit: 0 all passed, 130 stopped by Ctrl-C or kill, 1 anything else. Every group's output is printed, failed ones last.
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

GROUP = 6          # files per pytest process: starting one costs about half a second
PYTEST = [sys.executable, "-m", "pytest", "-q", "--rootdir", "."]


RUNNING: set[subprocess.Popen] = set()


def pytest(*args: str, root: Path | None = None) -> subprocess.CompletedProcess:
    """root: a temp folder for this process alone. pytest keeps no folder of a run that passed (pyproject.toml), so in a
    shared one the next run took its number, lost its lock, and had its files deleted by a third (#1129, 2027-01-02)."""
    env = {**os.environ, "PYTEST_DEBUG_TEMPROOT": str(root)} if root else None
    with subprocess.Popen([*PYTEST, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          errors="replace", env=env) as proc:
        RUNNING.add(proc)
        try:
            output = proc.communicate()[0]
        finally:
            RUNNING.discard(proc)
    return subprocess.CompletedProcess(proc.args, proc.returncode, output)


def stop_running() -> None:
    """A Ctrl-C in a terminal reached each pytest too, so its tests clean up. Whoever missed it gets one after a second,
    and who is still there ten seconds later is killed."""
    for seconds, stop in ((1, signal.SIGINT), (10, signal.SIGKILL)):
        until = time.monotonic() + seconds
        while RUNNING and time.monotonic() < until:
            time.sleep(0.1)
        for proc in list(RUNNING):
            proc.send_signal(stop)


def temp_folder() -> Path:
    """A folder for this run. The ones of runs that are over go first: a full /tmp has no inodes left (2026-12-21).
    "pytest" has to be in its name: test_agy_jail.py lists /tmp and skips those."""
    for old in Path(tempfile.gettempdir()).glob("pytest-rs[0-9]*-*"):
        try:
            os.kill(int(old.name[9:].split("-")[0]), 0)
        except ProcessLookupError:
            shutil.rmtree(old, ignore_errors=True)
        except (PermissionError, ValueError):
            continue
    return Path(tempfile.mkdtemp(prefix=f"pytest-rs{os.getpid()}-"))


def groups(files: list[Path], size: int = GROUP) -> list[list[Path]]:
    """Each group takes the biggest file left and fills up with the smallest, so the long ones start first."""
    todo = sorted(files, key=lambda f: (-f.stat().st_size, str(f)))
    out = []
    while todo:
        out.append([todo.pop(0)])
        while todo and len(out[-1]) < size:
            out[-1].append(todo.pop())
    return out


def run(group: list[Path], root: Path) -> tuple[list[Path], int, str, float]:
    start = time.monotonic()
    root.mkdir()
    done = pytest("-rfs", *(f"./{f}" for f in group), root=root)
    output = done.stdout
    if done.returncode == 0:
        shutil.rmtree(root, ignore_errors=True)
    else:
        output += f"\nIts temp folder, until the next run: {root}"
    return group, done.returncode, output, time.monotonic() - start


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-j", type=int, default=3, metavar="N", help="pytest processes at once")
    ap.add_argument("dir", nargs="?", default="tests")
    a = ap.parse_args(argv)
    found = pytest("--collect-only", a.dir)
    tests = [line for line in found.stdout.splitlines() if "::" in line]
    if found.returncode != 0 or a.j < 1:
        print(f"{found.stdout.strip()}\nrun_suite: pytest can't collect {a.dir} (exit {found.returncode}), or -j below 1")
        return 1
    files = sorted({Path(line.split("::")[0]) for line in tests})
    start, failed = time.monotonic(), []
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    temp = temp_folder()
    with ThreadPoolExecutor(a.j) as pool:
        try:
            for job in as_completed([pool.submit(run, g, temp / str(i)) for i, g in enumerate(groups(files))]):
                group, code, output, seconds = job.result()
                if code != 0:
                    failed.append((group, code, output))
                    continue
                print(f"-- {seconds:.0f} s: {' '.join(f.name for f in group)}\n{output.strip()}", flush=True)
        except KeyboardInterrupt:
            pool.shutdown(wait=False, cancel_futures=True)
            stop_running()
            pool.shutdown()
            shutil.rmtree(temp, ignore_errors=True)
            print("\nrun_suite: stopped before the end")
            return 130
    if not failed:
        shutil.rmtree(temp, ignore_errors=True)
    for group, code, output in failed:
        print(f"\n== FAILED (pytest exit {code}): {' '.join(map(str, group))}\n{output.strip()}")
    print(f"\nrun_suite: {len(tests)} tests in {len(files)} files, {len(failed)} groups failed, "
          f"{time.monotonic() - start:.0f} s, {a.j} at once")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
