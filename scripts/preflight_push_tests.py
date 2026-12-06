#!/usr/bin/env python3
"""Run tests that mention files changed on the branch or in the working tree."""

import math
import os
import re
import subprocess
import sys
from pathlib import Path

GENERIC_NAMES = {
    "README.md", "CHANGELOG.md", "HANDOFF.md", "__init__.py", "conftest.py",
    "justfile", ".gitignore",
}


def git(*args):
    return subprocess.run(
        ["git", *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=5,
    )


def find_base():
    base = os.environ.get("PREFLIGHT_PUSH_BASE", "origin/main")
    result = git("rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}")
    if result.returncode:
        result = git("merge-base", "HEAD", "main")
    return os.fsdecode(result.stdout).strip() if result.returncode == 0 else None


def changed_files(base):
    revisions = [(f"{base}...HEAD",), ("HEAD",)]
    ancestry = git("rev-list", "--parents", "-n", "1", "HEAD")
    ancestry.check_returncode()
    _, *parents = os.fsdecode(ancestry.stdout).split()
    if len(parents) > 1:
        # If the comparison tip is already a parent of HEAD, the branch diff
        # omits the files brought in by that parent. Include both the changes
        # since the parents diverged and the merge result relative to each parent.
        fork = git("merge-base", "--octopus", *parents)
        if fork.returncode != 1:  # unrelated histories have no shared ancestor
            fork.check_returncode()
            revisions.append((os.fsdecode(fork.stdout).strip(), "HEAD"))
        revisions.extend((parent, "HEAD") for parent in parents)

    changed = set()
    for revision in revisions:
        result = git("diff", "--name-only", "--no-renames", "-z", *revision, "--")
        result.check_returncode()
        changed.update(Path(os.fsdecode(name)) for name in result.stdout.split(b"\0") if name)
    return changed


def select_tests(changed):
    tests = {path for path in Path("tests").glob("test_*.py") if path.is_file()}
    if Path("tests/conftest.py") in changed:
        return sorted(tests)

    selected = tests & changed
    references = set()
    module_stems = set()
    for path in changed:
        if path.parts[0] == "tests":
            continue
        if (
            path.parent in {Path("changelog.d"), Path("handoff.d")}
            and path.name.endswith(".md")
        ):
            continue
        if path.parent != Path("."):
            references.add(path.as_posix())
        if path.name not in GENERIC_NAMES:
            references.add(path.name)
            if path.suffix == ".py":
                module_stems.add(path.stem)

    if references or module_stems:
        for test in tests - selected:
            source = test.read_text(encoding="utf-8", errors="replace")
            if any(ref in source for ref in references) or module_stems.intersection(
                re.findall(r"\w+", source)
            ):
                selected.add(test)
    return sorted(selected)


def stamp_path():
    """Per-repo (per-worktree) record of a passing --full run: `<git-dir>/preflight-push-tests.ok`."""
    result = git("rev-parse", "--git-dir")
    return Path(os.fsdecode(result.stdout).strip(), "preflight-push-tests.ok") if result.returncode == 0 else None


def head_and_clean():
    """(HEAD sha, True when no tracked file differs from HEAD)."""
    head = git("rev-parse", "HEAD")
    dirty = git("diff", "--quiet", "HEAD", "--")
    return (os.fsdecode(head.stdout).strip() if head.returncode == 0 else None), dirty.returncode == 0


def venv_python():
    """`.venv/bin/python` of this worktree, else of the main repo (git's common dir), else None."""
    own = Path(".venv/bin/python").absolute()
    if own.is_file():
        return own
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode == 0:
        main_venv = Path(os.fsdecode(common.stdout).strip()).parent / ".venv" / "bin" / "python"
        if main_venv.is_file():
            return main_venv
    return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    full = argv == ["--full"]
    if argv and not full:
        print("usage: preflight_push_tests.py [--full]", file=sys.stderr)
        return 2
    # The hook sets cwd to the repo root, even when called from a subdirectory. Prefer the worktree's own .venv,
    # then the main repo's (worktrees usually have none, and system python3 may lack pytest).
    python = venv_python()
    # A venv interpreter may be a symlink to the system Python.
    if python and Path(sys.executable).absolute() != python:
        os.execv(python, [str(python), sys.argv[0], *argv])

    head, clean = head_and_clean()
    stamp = stamp_path()
    if not full and stamp and head and clean and stamp.is_file() and stamp.read_text().strip() == head:
        print(f"preflight push-tests: a --full run already passed on {head[:12]}; allowed")
        return 0

    base = find_base()
    changed = changed_files(base) if base else set()
    selected = select_tests(changed)
    print(f"preflight push-tests: {len(changed)} files changed, "
          f"{len(selected)} test files selected", flush=True)
    if not base:
        print("no base, skipped")
        return 0
    if not selected:
        print("no tests touch the changed files")
        return 0

    budget = None
    if not full:
        budget = float(os.environ.get("PREFLIGHT_PUSH_BUDGET", "90"))
        if not math.isfinite(budget) or budget <= 0:
            raise ValueError("PREFLIGHT_PUSH_BUDGET must be a positive number")
    command = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
               *map(str, selected)]
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", timeout=budget,
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        print(f"selected tests did not finish in {budget:g} s. Commit everything, then run them with no "
              "time limit: `python3 scripts/preflight_push_tests.py --full`. A pass there is recorded "
              "for this exact commit and lets the push through.")
        return 1
    if result.returncode:
        print("Selected test files:", *selected)
        print("\n".join(result.stdout.splitlines()[-40:]))
        return 1
    if full:
        if not (stamp and head and clean):
            print("passed, but not recorded: commit every tracked change first, so the pass belongs to a commit")
            return 1
        stamp.write_text(head + "\n")
        print(f"passed; recorded for {head[:12]}: the next git push of this commit is allowed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"preflight push-tests: {exc}")
