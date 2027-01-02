#!/usr/bin/env python3
"""Run every test pytest finds, a few pytest processes at a time.

One serial run took 17 to 18 minutes in CI on 2027-01-01 (311 files, the slowest about 95 s), and each merge starts two.
pytest itself names the files first, so a file that can't load fails the run and none is left out.
A file always runs whole in one process, so tests that share a container or a port in a file don't meet.

Usage: run_suite.py [-j N] [DIR]     from the repo's root; N pytest processes at once (default 3: CI shares a desktop PC)
Exit: 0 all passed, 1 anything else. Every group's output is printed, failed ones last.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

GROUP = 6          # files per pytest process: starting one costs about half a second
PYTEST = [sys.executable, "-m", "pytest", "-q", "--rootdir", "."]


def pytest(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([*PYTEST, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")


def groups(files: list[Path], size: int = GROUP) -> list[list[Path]]:
    """Each group takes the biggest file left and fills up with the smallest, so the long ones start first."""
    todo = sorted(files, key=lambda f: (-f.stat().st_size, str(f)))
    out = []
    while todo:
        out.append([todo.pop(0)])
        while todo and len(out[-1]) < size:
            out[-1].append(todo.pop())
    return out


def run(group: list[Path]) -> tuple[list[Path], int, str, float]:
    start = time.monotonic()
    done = pytest("-rfs", *(f"./{f}" for f in group))
    return group, done.returncode, done.stdout, time.monotonic() - start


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
    with ThreadPoolExecutor(a.j) as pool:
        for job in as_completed([pool.submit(run, g) for g in groups(files)]):
            group, code, output, seconds = job.result()
            if code != 0:
                failed.append((group, code, output))
                continue
            print(f"-- {seconds:.0f} s: {' '.join(f.name for f in group)}\n{output.strip()}", flush=True)
    for group, code, output in failed:
        print(f"\n== FAILED (pytest exit {code}): {' '.join(map(str, group))}\n{output.strip()}")
    print(f"\nrun_suite: {len(tests)} tests in {len(files)} files, {len(failed)} groups failed, "
          f"{time.monotonic() - start:.0f} s, {a.j} at once")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
