#!/usr/bin/env python3
"""Keep the main checkout at origin/main, and say why when it can't be.

2026-12-06: the main checkout sat at #555 for 2.7 h after #546 merged. auto-maintain's local uv.lock edit (byte-
identical to what #546 merged) made every `git pull --ff-only` abort, the merge loop hid that behind `| tail -1`,
and the uv.lock heal only runs at session start and at 03:00. Hooks and crons ran old code the whole time.

  sync_main.py --check   one line: up to date, or N commits behind and which local files block the fast-forward
                         (exit 0 up to date or not applicable, 1 behind). Health calls this.
  sync_main.py           fetch, then fast-forward main. If only uv.lock blocks it and the local uv.lock is byte-
                         identical to origin/main's, `uv-lock-pr.py heal` drops the edit and fast-forwards. Anything
                         else that blocks: stop and name it (exit 1). Real local changes are never discarded.
"""
import argparse
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCKFILE = "uv.lock"


def git(repo, *args, timeout=60, check=False):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=timeout,
                          check=check)


def status(repo, fetch):
    """(state, detail): state is 'n/a', 'current', or 'behind'; detail has behind count and blocking files."""
    if git(repo, "branch", "--show-current").stdout.strip() != "main":
        return "n/a", {"reason": "not on main"}
    if fetch:
        f = git(repo, "fetch", "-q", "origin", "main", timeout=30)
        if f.returncode:
            return "n/a", {"reason": f"fetch failed: {f.stderr.strip()[:120]}"}
    if git(repo, "rev-parse", "--verify", "-q", "origin/main").returncode:
        return "n/a", {"reason": "no origin/main"}
    counts = git(repo, "rev-list", "--left-right", "--count", "HEAD...origin/main").stdout.split()
    ahead, behind = (int(counts[0]), int(counts[1])) if len(counts) == 2 else (0, 0)
    if behind == 0:
        return "current", {"ahead": ahead}
    incoming = set(git(repo, "diff", "--name-only", "HEAD", "origin/main").stdout.split())
    dirty = set(git(repo, "diff", "--name-only", "HEAD").stdout.split())
    untracked = set(git(repo, "ls-files", "--others", "--exclude-standard").stdout.split())
    blockers = sorted((dirty | untracked) & incoming)
    return "behind", {"behind": behind, "ahead": ahead, "blockers": blockers}


def describe(state, detail):
    if state == "n/a":
        return f"main sync: not checked ({detail['reason']})"
    if state == "current":
        return "main checkout is at origin/main"
    msg = f"main checkout is {detail['behind']} commit(s) behind origin/main"
    if detail["ahead"]:
        msg += f" and {detail['ahead']} ahead (diverged: fast-forward impossible)"
    if detail["blockers"]:
        msg += "; local changes block the fast-forward: " + ", ".join(detail["blockers"])
    return msg


def sync(repo):
    state, detail = status(repo, fetch=True)
    print(describe(state, detail))
    if state != "behind":
        return 0
    if detail["ahead"]:
        print("STOP: main has local commits; not touching it")
        return 1
    blockers = detail["blockers"]
    if blockers == [LOCKFILE]:
        heal = subprocess.run([sys.executable, str(Path(__file__).with_name("uv-lock-pr.py")), "heal",
                               "--repo", str(repo)],
                              capture_output=True, text=True, timeout=120)
        print(f"uv.lock heal: {heal.stdout.strip() or heal.stderr.strip()}")
        state, detail = status(repo, fetch=False)
        if state == "current":
            print("fast-forwarded to origin/main")
            return 0
        print("STOP: " + describe(state, detail) + " (a uv.lock that differs from origin/main is real work)")
        return 1
    if blockers:
        print("STOP: commit, stash or drop those changes yourself; nothing was discarded")
        return 1
    ff = git(repo, "merge", "-q", "--ff-only", "origin/main")
    if ff.returncode:
        print(f"STOP: fast-forward refused: {(ff.stderr or ff.stdout).strip()[:200]}")
        return 1
    print("fast-forwarded to origin/main")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", type=Path, default=REPO)
    ap.add_argument("--check", action="store_true", help="report only; exit 1 when behind")
    ap.add_argument("--no-fetch", action="store_true", help="with --check: use the last fetched origin/main")
    a = ap.parse_args()
    if a.check:
        state, detail = status(a.repo, fetch=not a.no_fetch)
        print(describe(state, detail))
        return 1 if state == "behind" else 0
    return sync(a.repo)


if __name__ == "__main__":
    raise SystemExit(main())
