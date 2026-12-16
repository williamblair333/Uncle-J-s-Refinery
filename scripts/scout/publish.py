#!/usr/bin/env python3
"""Repo scout on the agent account: keep one branch, push it as one AGit PR.

The agent account runs scout in a DEDICATED clone (never its shared work clone). Each cycle:
  1. prepare: fetch origin main; check out branch scout-auto. A new branch, or one whose tip is
     already in main (its PR merged), restarts from origin/main. Otherwise scout-auto is rebased onto
     origin/main, so finds and answers not yet merged carry over. A conflict aborts the rebase and
     the cycle stops before scout runs.
  2. scout runs (scripts/scout/run.py run) and writes scout/answers.json and its find pages.
  3. publish: every changed path must be scout/answers.json, scout/finds/<slug>.md or
     scout/handoffs/<slug>.md; anything else stops the cycle. The changes are committed and the
     branch is pushed to refs/for/main with one fixed topic, so the same PR updates until merged.

Before the push, the whole outgoing range (origin/main..HEAD) is checked again: only allowlisted paths,
each a plain 100644 file. That also catches commits replayed onto the branch. Git runs with no repo hooks
and no fsmonitor.

Threat model. agent runs main's code by design, like auto-maintain: main is protected, and a compromised
main is out of scope (this code can't defend against its own replacement). The cycle defends against
scout's inputs (GitHub data, model output) reaching anything but scout's own files. Accepted: a rebase
can drop a scout commit whose change main already has (cherry-pick); answers.json rebuilds on the next
run. Not yet proven: that `-o force-push=true` updates an existing AGit PR in place (qf-canary #21
proved only a first AGit push); the go-live root script's check mode proves it on qf-canary
(a double push on one topic must leave one PR with the second head) and refuses to go live otherwise.

Usage: publish.py cycle [--repo DIR]   (also: prepare, publish)
"""
import argparse
import datetime
import fcntl
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scout import store  # noqa: E402

BRANCH = "scout-auto"
TOPIC = "scout-auto"
REMOTE = "origin"
MAIN = "main"
AGIT_REFSPEC = f"HEAD:refs/for/{MAIN}"  # same form as the tier PRs (qf-tier-agit.sh)
_ALLOWED = re.compile(r"scout/answers\.json|scout/(?:finds|handoffs)/[A-Za-z0-9_.-]+\.md")
REPO_ROOT = Path(__file__).resolve().parents[2]


class PublishError(RuntimeError):
    pass


def allowed(path: str) -> bool:
    """True for the only files a scout run may change in the repo."""
    if not _ALLOWED.fullmatch(path):
        return False
    return all(part not in (".", "..") and not part.startswith(".") for part in path.split("/"))


# No repo-controlled hooks or fsmonitor helpers ever run from a cycle.
_GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run([*_GIT, "-C", str(root), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        first = next((ln for ln in r.stderr.splitlines() if ln.strip()), "")
        raise PublishError(f"git {args[0]} failed: {first[:200]}")
    return r


def _dirty(root: Path) -> list[str]:
    out = _git(root, "status", "--porcelain", "-z", "--untracked-files=all").stdout
    paths, entries = [], out.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        if entry:
            paths.append(entry[3:])
            if entry[0] in "RC":  # a rename/copy is followed by its source path
                paths.append(entries[i + 1])
                i += 1
        i += 1
    return paths


def prepare(root: Path) -> None:
    dirty = _dirty(root)
    if dirty:
        raise PublishError(f"dirty clone, not touching it: {', '.join(dirty[:5])}")
    _git(root, "fetch", "-q", REMOTE, MAIN)
    upstream = f"{REMOTE}/{MAIN}"
    _git(root, "update-ref", f"refs/remotes/{upstream}", "FETCH_HEAD")
    exists = _git(root, "rev-parse", "--verify", "-q", f"refs/heads/{BRANCH}", check=False).returncode == 0
    if not exists:
        _git(root, "checkout", "-q", "-B", BRANCH, upstream)
        return
    _git(root, "checkout", "-q", BRANCH)
    merged = _git(root, "merge-base", "--is-ancestor", "HEAD", upstream, check=False).returncode == 0
    if merged:
        _git(root, "checkout", "-q", "-B", BRANCH, upstream)
        return
    if _git(root, "rebase", "-q", upstream, check=False).returncode != 0:
        _git(root, "rebase", "--abort", check=False)
        raise PublishError(f"rebase of {BRANCH} onto {upstream} conflicted; aborted, needs a human")


def _check_outgoing(root: Path) -> None:
    """Everything the push would add to main: only allowlisted paths, each a plain 100644 file."""
    upstream = f"{REMOTE}/{MAIN}"
    changed = [p for p in _git(root, "diff", "--name-only", "-z", "--no-renames", upstream, "HEAD")
               .stdout.split("\0") if p]
    refused = [p for p in changed if not allowed(p)]
    if refused:
        raise PublishError(f"outgoing commits touch paths scout doesn't own: {', '.join(refused[:5])}")
    if not changed:
        return
    entries = {}
    for entry in _git(root, "ls-tree", "-z", "HEAD", "--", *changed).stdout.split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            entries[path] = meta.split()[:2]
    bad = [p for p in changed if entries.get(p) != ["100644", "blob"]]
    if bad:
        raise PublishError(f"outgoing paths must be plain files (100644, no symlink, no deletion): "
                           f"{', '.join(bad[:5])}")


def publish(root: Path, date: str) -> str:
    """Commit scout's changes and push the branch as the scout AGit PR. Returns pushed|nothing."""
    dirty = _dirty(root)
    refused = [p for p in dirty if not allowed(p)]
    if refused:
        raise PublishError(f"refusing to publish paths scout doesn't own: {', '.join(refused[:5])}")
    if dirty:
        _git(root, "add", "--", *dirty)
        _git(root, "commit", "-q", "-m", f"scout: finds and answers {date}",
             "-m", "Written by the repo scout on the agent account (scripts/scout/publish.py).")
    ahead = int(_git(root, "rev-list", "--count", f"{REMOTE}/{MAIN}..HEAD").stdout.strip() or 0)
    if ahead == 0:
        return "nothing"
    _check_outgoing(root)
    description = ("Repo scout finds and answers not yet on main. Opened and updated by "
                   "scripts/scout/publish.py on the agent account; merging it resets the branch.")
    _git(root, "push", "-q", REMOTE, AGIT_REFSPEC, "-o", f"topic={TOPIC}",
         "-o", f"title=scout: finds and answers (through {date})", "-o", f"description={description}",
         "-o", "force-push=true")
    return "pushed"


def _run_scout(root: Path) -> int:
    return subprocess.run([sys.executable, str(root / "scripts" / "scout" / "run.py"), "run"],
                          cwd=root).returncode


def _log(root: Path, msg: str) -> None:
    print(msg, file=sys.stderr)
    try:
        store.log(store.Paths(root, state_dir=store.resolve_state_dir()), msg)
    except (OSError, ValueError):
        pass


def _disabled(root: Path) -> bool:
    from scout import run
    return run._is_disabled(store.Paths(root, state_dir=store.resolve_state_dir()))


def cycle(root: Path, run_scout=_run_scout, date: str | None = None) -> int:
    date = date or datetime.date.today().isoformat()
    if _disabled(root):
        print("switched off by disabled-features (uncle-j-repo-scout)")
        return 0
    git_dir = Path(_git(root, "rev-parse", "--absolute-git-dir").stdout.strip())
    fd = os.open(git_dir / "scout-publish.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _log(root, "publish: another cycle is running; skipped")
            return 1
        try:
            prepare(root)
        except PublishError as e:
            _log(root, f"publish: prepare stopped: {e}")
            return 1
        rc = run_scout(root)
        try:
            result = publish(root, date)
        except PublishError as e:
            _log(root, f"publish: {e}")
            return 1
        print(f"publish: {result}")
        return rc
    finally:
        os.close(fd)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("cycle", "prepare", "publish"))
    ap.add_argument("--repo", type=Path, default=REPO_ROOT)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "cycle":
            return cycle(a.repo)
        if a.cmd == "prepare":
            prepare(a.repo)
            return 0
        print(publish(a.repo, datetime.date.today().isoformat()))
        return 0
    except PublishError as e:
        print(f"publish: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
