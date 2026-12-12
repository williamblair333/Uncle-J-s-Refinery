#!/usr/bin/env python3
"""Reject invention content before a mirrored push."""
import os
import re
import subprocess
import sys


def git(*args, cwd=None, check=True):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=check, capture_output=True,
        stdin=subprocess.DEVNULL,
        env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1"),
    )


def read(*args):
    return git(*args).stdout


def lists_mirror(rev):
    path = ".quality/mirrors.txt"
    if not read("ls-tree", "-z", rev, "--", path):
        return False
    lines = read("show", f"{rev}:{path}").decode().splitlines()
    return any(line.strip() and not line.lstrip().startswith("#") for line in lines)


def mirrored(remote, tip):
    """The pushed tip's list, or the remote main's list as last fetched.

    A branch can't switch the hook off by emptying mirrors.txt in its own commit: the mirror list that counts
    is the one on main (changed only by break-glass), as well as the pushed one.
    """
    main = f"refs/remotes/{remote}/main"
    has_main = git("rev-parse", "--verify", "--quiet", main + "^{commit}", check=False).returncode == 0
    return lists_mirror(tip) or (has_main and lists_mirror(main))


def offending(commit, data):
    if data and not data.endswith(b"\0"):
        raise ValueError
    for raw in data.split(b"\0")[:-1]:
        path = raw.decode()
        if path.startswith("inventions/"):
            return path
        if path.rsplit("/", 1)[-1] == "SOURCE.md":
            content = read("show", f"{commit}:{path}").decode()
            if re.search(r"^\s*invention:\s*yes\s*$", content, re.I | re.M):
                return path
    return None


def oid(value):
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value):
        raise ValueError
    return int(value, 16)


def inspect_push(remote, tip, old):
    if not mirrored(remote, tip):
        return None
    path = offending(tip, read("ls-tree", "-r", "-z", "--name-only", tip))
    if path:
        return path

    exclude = f"--remotes={remote}"
    if oid(old):
        # A missing object is normal after someone else updated the remote.
        result = git("rev-parse", "--verify", "--quiet", old + "^{commit}", check=False)
        if result.returncode == 0:
            exclude = old
        elif result.returncode != 1 or result.stderr:
            raise ValueError
    for commit in read("rev-list", tip, "--not", exclude).decode().splitlines():
        if not oid(commit):
            raise ValueError
        paths = read("diff-tree", "--root", "--no-commit-id", "-r", "-z",
                     "--name-only", "--diff-filter=AMRC", "-m", commit)
        path = offending(commit, paths)
        if path:
            return path
    return None


def main():
    _, remote, _ = sys.argv
    os.chdir(read("rev-parse", "--show-toplevel").decode().removesuffix("\n"))
    for line in sys.stdin.buffer:
        local, tip, target, old = line.decode().split()
        if not oid(tip):
            continue
        path = inspect_push(remote, tip, old)
        if path:
            print(f"invention-prepush: push refused {local!r} -> {target!r}: {path!r}",
                  file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print("invention-prepush: error, push refused", file=sys.stderr)
        sys.exit(1)
