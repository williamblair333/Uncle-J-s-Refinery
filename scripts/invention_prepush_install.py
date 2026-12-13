#!/usr/bin/env python3
"""Manage the shared pre-push hook for one or more worktrees."""
import argparse
import subprocess
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "hooks/git/invention-prepush.py"


def manage(repo, action):
    git = ["git", "-C", repo]
    common = subprocess.run(git + ["rev-parse", "--git-common-dir"],
                            capture_output=True, check=True, text=True)
    hook = repo / common.stdout.removesuffix("\n") / "hooks/pre-push"
    config = subprocess.run(git + ["config", "--get", "core.hooksPath"],
                            capture_output=True)
    if config.returncode == 0:
        return "hookspath"
    if config.returncode != 1 or config.stderr:
        return "error"

    if hook.is_symlink():
        if (hook.parent / hook.readlink()).absolute() != SOURCE:
            return "blocked"
        if action == "uninstall":
            hook.unlink()
            return "missing"
        return "installed"
    if hook.exists():
        return "blocked"
    if action == "install":
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.symlink_to(SOURCE)
        return "installed"
    return "missing"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "uninstall", "check"])
    parser.add_argument("repos", nargs="+", type=Path)
    args = parser.parse_args()
    expected = "missing" if args.action == "uninstall" else "installed"
    success = True
    for repo in args.repos:
        try:
            status = manage(repo, args.action)
        except (OSError, subprocess.CalledProcessError):
            status = "error"
        print(f"{repo}: {status}")
        success &= status == expected
    return int(not success)


if __name__ == "__main__":
    raise SystemExit(main())
