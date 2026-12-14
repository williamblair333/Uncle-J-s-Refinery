#!/usr/bin/env python3
"""Git pre-push hook: run the push tests for pushes no Claude hook sees (q70).

The PreToolUse gate (push-runs-tests in .claude/preflight.toml) only sees a `git push`
typed as a Bash tool call. A push from inside a script (ship.sh, a just recipe) skipped
it, which is how 12-06 #587 went out with a failing test. Installed as
.git/hooks/pre-push by install.sh, this hook runs scripts/preflight_push_tests.py for
the pushed commit. When the gate already passed on this commit it left a stamp, and
the run here ends at once ("already passed").

git gives one line per ref on stdin: <local ref> <local sha> <remote ref> <remote sha>.
- a deletion (local sha all zeros) needs no tests;
- a commit the remote already has (reachable from its tracking refs) needs none;
- anything else must be the checked-out HEAD, since the tests run on the checkout.
Bypass, as for any git hook: `git push --no-verify` (say why in the PR).
"""
import os
import subprocess
import sys
from pathlib import Path

PREFLIGHT = Path(__file__).resolve().parent / "preflight_push_tests.py"


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=60)


def main(argv, stdin):
    remote = argv[1] if len(argv) > 1 else "origin"
    head = git("rev-parse", "--verify", "HEAD")
    head = head.stdout.strip() if head.returncode == 0 else ""
    needs_tests = False
    for line in stdin.read().splitlines():
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 4:
            print(f"pre-push tests: unexpected input from git: {line!r}", file=sys.stderr)
            return 1
        local_ref, local_sha = parts[0], parts[1]
        if set(local_sha) == {"0"}:
            continue
        commit = git("rev-parse", "--verify", f"{local_sha}^{{commit}}")
        if commit.returncode:
            # A tag of a tree or blob: nothing to test.
            continue
        commit = commit.stdout.strip()
        # q91: a commit already on origin/main passed review and CI. Pushing it to another remote
        # (scripts/public_mirror_push.sh pushes main to a bare GitHub URL, where `--remotes=<url>` matches no
        # tracking ref) needs no re-test; on 12-14 the full preflight hit its time limit there and refused.
        exclude = [f"--remotes={remote}"]
        if git("rev-parse", "--verify", "-q", "refs/remotes/origin/main").returncode == 0:
            exclude.append("refs/remotes/origin/main")
        new = git("rev-list", "--max-count=1", commit, "--not", *exclude)
        if new.returncode:
            print(f"pre-push tests: git rev-list failed: {new.stderr.strip()}", file=sys.stderr)
            return 1
        if not new.stdout.strip():
            continue
        if commit != head:
            print(f"pre-push tests: {local_ref} is at {commit[:12]}, not the checked-out HEAD "
                  f"({head[:12] or 'none'}). The push tests run on the checkout: check it out and push "
                  "again.", file=sys.stderr)
            return 1
        needs_tests = True
    if not needs_tests:
        return 0
    top = git("rev-parse", "--show-toplevel")
    if top.returncode:
        print(f"pre-push tests: no work tree: {top.stderr.strip()}", file=sys.stderr)
        return 1
    env = dict(os.environ)
    env.pop("PREFLIGHT_COMMAND", None)
    # git runs hooks with GIT_DIR set; the tests may run git in other repos.
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX"):
        env.pop(name, None)
    result = subprocess.run([sys.executable, str(PREFLIGHT)], cwd=top.stdout.strip(), env=env,
                            stdin=subprocess.DEVNULL, stdout=sys.stderr, stderr=sys.stderr)
    if result.returncode:
        print("pre-push tests: push refused. Fix the failing tests, or run them with no time limit: "
              "`python3 scripts/preflight_push_tests.py --full`.", file=sys.stderr)
    return result.returncode


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv, sys.stdin))
    except (OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"pre-push tests: {exc}")
