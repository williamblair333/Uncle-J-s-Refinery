#!/usr/bin/env python3
"""Preview or remove clean Git worktrees whose commits are merged."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def git(repo, *args):
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", repo, *args],
        capture_output=True, encoding=sys.getfilesystemencoding(), errors="surrogateescape",
    )


def worktrees(repo):
    result = git(repo, "worktree", "list", "--porcelain", "-z")
    result.check_returncode()
    for record in result.stdout.split("\0\0"):
        if record:
            yield dict(field.partition(" ")[::2] for field in record.split("\0") if field)


def classify(tree, repo, checkout, base, main):
    path = Path(tree["worktree"])
    if main:
        return "main", []
    if "locked" in tree:
        return "locked", []
    if path.resolve() == checkout:
        return "current checkout", []
    if "prunable" in tree or "bare" in tree or not path.is_dir():
        return "unavailable", []

    status = git(path, "status", "--porcelain", "-z", "--untracked-files=all",
                 "--ignore-submodules=none")
    if status.returncode:
        return "status failed", []
    exclusions = set()
    for entry in status.stdout.split("\0")[:-1]:
        if entry == "?? .venv" and (path / ".venv").is_symlink():
            exclusions.add("/.venv")
        elif entry.startswith("?? .first-run-gate/") and not (path / ".first-run-gate").is_symlink():
            exclusions.add("/.first-run-gate/")
        else:
            return "dirty", []

    tip = tree.get("HEAD")
    if not tip or ("branch" not in tree and "detached" not in tree):
        return "unknown HEAD", []
    ancestry = git(repo, "merge-base", "--is-ancestor", tip, base)
    if ancestry.returncode:
        return ("unmerged" if ancestry.returncode == 1 else "ancestry check failed"), []

    merged = "merged"
    if "branch" in tree:
        upstream = git(repo, "for-each-ref", "--format=%(upstream:track)", tree["branch"])
        if upstream.stdout.strip() == "[gone]":
            merged = "merged, upstream gone"
    return merged, sorted(exclusions)


def remove_worktree(repo, path, exclusions):
    if not exclusions:
        return git(repo, "worktree", "remove", "--", path)

    # Git checks untracked files again during removal. Supply the exceptions
    # for this command only, preserving the existing global ignore rules.
    configured = git(path, "config", "--path", "--get", "core.excludesFile")
    if configured.returncode == 0:
        existing = Path(configured.stdout.removesuffix("\n"))
        if not existing.is_absolute():
            existing = Path(path) / existing
    else:
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        existing = config_home / "git" / "ignore"

    with tempfile.TemporaryDirectory(prefix="worktree-cleanup-") as temp:
        ignore_file = Path(temp) / "exclude"
        original = existing.read_bytes() if existing.is_file() else b""
        ignore_file.write_bytes(original + b"\n" + "\n".join(exclusions).encode() + b"\n")
        return git(repo, "-c", f"core.excludesFile={ignore_file}", "worktree", "remove", "--", path)


def apply(repo, checkout, base, candidates):
    failed = False
    for tree in candidates:
        path = tree["worktree"]
        ref = tree.get("branch")
        tip = tree["HEAD"]
        # Recheck the reported path, HEAD, lock and status before each removal.
        current = next((entry for entry in worktrees(repo) if entry["worktree"] == path), None)
        if current != tree:
            print(f"Skipped {path!r}: worktree changed", file=sys.stderr)
            failed = True
            continue
        reason, exclusions = classify(current, repo, checkout, base, main=False)
        if not reason.startswith("merged"):
            print(f"Skipped {path!r}: {reason}", file=sys.stderr)
            failed = True
            continue

        try:
            removed = remove_worktree(repo, path, exclusions)
        except OSError as exc:
            print(f"Could not remove {path!r}: {exc}", file=sys.stderr)
            failed = True
            continue
        if removed.returncode:
            print(f"Could not remove {path!r}: {removed.stderr.strip()}", file=sys.stderr)
            failed = True
            continue
        print(f"Removed worktree {path!r} at {tip}")
        if ref:
            branch = ref.removeprefix("refs/heads/")
            if git(repo, "rev-parse", "--verify", ref).stdout.strip() != tip:
                print(f"Kept branch {branch}: tip changed", file=sys.stderr)
                failed = True
                continue
            deleted = git(repo, "branch", "-d", "--", branch)
            if deleted.returncode:
                print(f"Kept branch {branch}: {deleted.stderr.strip()}", file=sys.stderr)
                failed = True
            else:
                print(f"Deleted branch {branch} at {tip}")
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="fetch origin and perform cleanup")
    parser.add_argument("--base", default="origin/main", help="base ref (default: origin/main)")
    parser.add_argument("--repo", default=".", help="checkout to inspect (default: current directory)")
    args = parser.parse_args()

    try:
        root = git(args.repo, "rev-parse", "--show-toplevel")
        root.check_returncode()
        checkout = Path(root.stdout.removesuffix("\n")).resolve()
        if args.apply:
            git(args.repo, "fetch", "-q", "origin").check_returncode()
        base = git(args.repo, "rev-parse", "--verify", "--end-of-options", f"{args.base}^{{commit}}")
        base.check_returncode()
        base_tip = base.stdout.strip()

        candidates = []
        kept = 0
        for index, tree in enumerate(worktrees(args.repo)):
            reason, _ = classify(tree, args.repo, checkout, base_tip, main=index == 0)
            if reason.startswith("merged"):
                action = "REMOVE"
                candidates.append(tree)
            else:
                action = "KEEP"
                kept += 1
            path = tree["worktree"].replace("\n", r"\n").replace("\r", r"\r")
            branch = tree.get("branch", "(detached)" if "detached" in tree else "-")
            branch = branch.removeprefix("refs/heads/")
            print(f"{action} {path} {branch} {reason} sha={tree.get('HEAD', '-')}")
        print(f"Summary: {kept} KEEP, {len(candidates)} REMOVE", flush=True)
        return apply(args.repo, checkout, base_tip, candidates) if args.apply else 0
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Worktree cleanup failed: {getattr(exc, 'stderr', None) or exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
