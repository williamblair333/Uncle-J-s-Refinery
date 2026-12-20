#!/usr/bin/env python3
"""Publish the nightly uv.lock update for review, or heal it after merge."""

import argparse
from datetime import date
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


BRANCH_PREFIX = "auto/uv-lock-"
LOCKFILE = "uv.lock"
# Held by auto-maintain across `uv lock` (and by heal), so heal never compares a
# lock that an upgrade is rewriting. auto-maintain sets UV_LOCK_HELD=1 for the
# heal it runs itself, because it already holds this lock.
LOCK_GUARD = Path("state") / "uv-lock.lock"


class _NoRedirect(HTTPRedirectHandler):
    """urllib copies Authorization onto a redirect, even to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = build_opener(_NoRedirect)


class Failure(Exception):
    """A diagnostic safe to print without exposing credentials."""


def git(repo, *args, timeout=None, input_bytes=None, allowed=(0,), failure=None):
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            input=input_bytes,
            capture_output=True,
            timeout=timeout,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except subprocess.TimeoutExpired:
        raise Failure(f"git {args[0]} timed out") from None
    if result.returncode not in allowed:
        raise Failure(failure or f"git {args[0]} failed")
    return result


def gitea_settings(repo, upstream_repo=None):
    api = os.environ.get("GITEA_API")
    token = os.environ.get("GITEA_TOKEN")
    if upstream_repo or not api or not token:
        origin_args = ("config", "--get", "remote.origin.url") if upstream_repo else (
            "remote", "get-url", "origin",
        )
        origin = urlsplit(git(repo, *origin_args).stdout.decode().strip())
        if origin.scheme not in ("http", "https") or not origin.hostname:
            raise Failure("origin must be an HTTP(S) URL or set GITEA_API and GITEA_TOKEN")
        host = origin.netloc.rsplit("@", 1)[-1]
        slug = origin.path.strip("/").removesuffix(".git")
        if upstream_repo:
            slug_pattern = r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+"
            if not re.fullmatch(slug_pattern, slug) or not re.fullmatch(slug_pattern, upstream_repo):
                raise Failure("origin and upstream must identify an owner and repository")
            api_root = api.partition("/api/v1/repos/")[0] if api else f"{origin.scheme}://{host}"
            api = f"{api_root}/api/v1/repos/{upstream_repo}"
        elif not api:
            api = urlunsplit((origin.scheme, host, f"/api/v1/repos/{slug}", "", ""))
        if not token:
            credentials = git(
                repo, "credential", "fill",
                input_bytes=f"protocol={origin.scheme}\nhost={host}\n\n".encode(),
                timeout=10,
                failure="git credential fill failed",
            ).stdout.decode().splitlines()
            token = next((line.partition("=")[2] for line in credentials
                          if line.startswith("password=")), "")
            if not token:
                raise Failure("git credential fill returned no password")
    return api.rstrip("/"), token


def gitea_request(api, token, endpoint, payload=None):
    method = "GET" if payload is None else "POST"
    try:
        request = Request(
            f"{api}/pulls{endpoint}",
            data=None if payload is None else json.dumps(payload).encode(),
            headers={"Authorization": f"token {token}", "Content-Type": "application/json"},
            method=method,
        )
        with _OPENER.open(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        raise Failure(f"Gitea {method} pulls returned HTTP {exc.code}") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise Failure(f"Gitea {method} pulls request failed") from None


def pr_url(pr):
    url = pr["html_url"]
    if not isinstance(url, str) or not url or any(char.isspace() for char in url):
        raise Failure("invalid Gitea pull request URL")
    return url


def push_lock(repo, content, base, branch, title, remote, description=None):
    worktree = Path(tempfile.mkdtemp(prefix="uv-lock-pr-"))
    added = False
    try:
        git(repo, "worktree", "add", "--detach", str(worktree), base)
        added = True
        (worktree / LOCKFILE).write_bytes(content)
        git(worktree, "add", "--", LOCKFILE)
        git(
            worktree, "commit", "--only", "-m", title, "-m",
            "Opened by scripts/uv-lock-pr.py (nightly auto-maintain); "
            "merge by hand after CI is green.",
            "--", LOCKFILE,
        )
        args = [f"HEAD:refs/heads/{branch}"]
        if description is not None:
            args = ["HEAD:refs/for/main", "-o", f"topic={branch}", "-o", f"title={title}",
                    "-o", "description=" + " ".join(description.splitlines())]
        git(worktree, "push", remote, *args, timeout=30, failure="push rejected")
    finally:
        if added:
            git(repo, "worktree", "remove", "--force", str(worktree))
        elif worktree.exists():
            worktree.rmdir()


def find_pr(api, token, upstream_repo, topic=None):
    prs = gitea_request(api, token, "?state=open&limit=50")
    if not isinstance(prs, list):
        raise Failure("invalid Gitea pull request list")
    for pr in prs:
        if (pr.get("base") or {}).get("ref") != "main":
            continue
        head = pr["head"]
        ref = head["ref"]
        if upstream_repo:
            slug = (head.get("repo") or {}).get("full_name") or ""
            if slug.casefold() != upstream_repo.casefold():
                continue
            # Gitea reports an AGit PR's head ref as "<pusher>/<topic>", e.g. agent-bot/uv-lock-20261220 (#845).
            name = ref.rsplit("/", 1)[-1]
            if re.fullmatch(r"(?:[^/]+/)?uv-lock-\d{8}", ref) and (topic is None or name == topic):
                return pr
        elif ref.startswith(BRANCH_PREFIX):
            return pr
    return None


def open_pr(repo, content, dry_run, base_ref, upstream_repo):
    api, token = gitea_settings(repo, upstream_repo)
    pr = find_pr(api, token, upstream_repo)
    today = date.today()
    title = f"chore(deps): uv.lock from auto-maintain {today}"
    branch = pr["head"]["ref"] if pr is not None else f"{BRANCH_PREFIX}{today:%Y%m%d}"
    url = pr_url(pr) if pr is not None else None
    remote = base_ref.split("/", 1)[0]
    if upstream_repo:
        branch = branch.rsplit("/", 1)[-1]  # topic: auto/uv-lock-X or agent-bot/uv-lock-X -> uv-lock-X
        base = base_ref
        if pr is not None:
            # AGit topics have no refs/heads branch. Build on the actual PR tip.
            git(repo, "fetch", "-q", "--refmap=", remote,
                f"refs/pull/{int(pr['number'])}/head", timeout=30)
            base = git(repo, "rev-parse", "FETCH_HEAD").stdout.decode().strip()
    else:
        # Reuse a branch left behind by a failed POST so retries fast-forward.
        base = remote_branch(repo, branch) or base_ref
    needs_push = content != git(repo, "show", f"{base}:{LOCKFILE}").stdout
    if pr is not None and not needs_push:
        print(f"OK no lock change vs PR branch {url}")
        return

    if dry_run:
        if pr is None:
            print(f"DRY RUN would push {branch} and open a PR against main")
        else:
            print(f"DRY RUN would push {branch} and update {url}")
        return

    body = (
        "This uv.lock update came from the nightly auto-maintain upgrade. "
        "Merge it by hand once CI is green.\n\n"
        "After merge, `uv-lock-pr.py heal` runs during auto-maintain and at "
        "session start. It restores the main checkout's dirty uv.lock so pulls work."
    )
    if needs_push:
        push_lock(repo, content, base, branch, title, remote, body if upstream_repo else None)
    if pr is not None:
        print(f"UPDATED {url}")
        return
    if upstream_repo:
        created = find_pr(api, token, upstream_repo, branch)
        if created is None:
            raise Failure(f"AGit push succeeded but no open PR found for {branch}")
    else:
        created = gitea_request(
            api, token, "", {"title": title, "body": body, "head": branch, "base": "main"},
        )
    print(f"OPENED {pr_url(created)}")


def remote_branch(repo, branch):
    """Fetch origin's <branch> into its tracking ref; its SHA, or None if absent."""
    git(repo, "check-ref-format", f"refs/heads/{branch}")
    listed = git(repo, "ls-remote", "--heads", "origin", f"refs/heads/{branch}",
                 timeout=30).stdout.decode().strip()
    if not listed:
        return None
    tracking_ref = f"refs/remotes/origin/{branch}"
    git(repo, "fetch", "-q", "origin", f"refs/heads/{branch}:{tracking_ref}", timeout=30)
    return git(repo, "rev-parse", tracking_ref).stdout.decode().strip()


def lock_changed(repo):
    # Against HEAD, so a staged lock counts as changed too.
    return git(repo, "diff", "--quiet", "HEAD", "--", LOCKFILE,
               allowed=(0, 1)).returncode == 1


def run(repo, action, dry_run, upstream_repo=None):
    if not lock_changed(repo):
        print("OK uv.lock clean")
        return
    base_remote = "origin"
    if upstream_repo:
        origin = git(repo, "config", "--get", "remote.origin.url").stdout.decode().strip()
        slug = urlsplit(origin).path.strip("/").removesuffix(".git")
        if slug.casefold() != upstream_repo.casefold():
            base_remote = "upstream"
    base_ref = f"{base_remote}/main"
    if upstream_repo:
        main_ref = f"+refs/heads/main:refs/remotes/{base_ref}"
        git(repo, "fetch", "-q", "--refmap=", base_remote, main_ref, timeout=30)
    else:
        git(repo, "fetch", "-q", base_remote, "main", timeout=30)
    upstream = git(repo, "show", f"{base_ref}:{LOCKFILE}").stdout
    content = (repo / LOCKFILE).read_bytes()
    if action == "open":
        if content == upstream:
            print(f"OK uv.lock already on {base_ref}")
        else:
            open_pr(repo, content, dry_run, base_ref, upstream_repo)
        return

    if content != upstream:
        print("OK uv.lock differs from origin/main; left alone")
        return
    # The index can hold a third version (staged C, work tree B). Restoring from
    # HEAD would drop C, so heal only when the index is HEAD's or origin/main's.
    head_lock = git(repo, "show", f"HEAD:{LOCKFILE}").stdout
    if git(repo, "show", f":{LOCKFILE}").stdout not in (head_lock, upstream):
        print("OK uv.lock index differs from origin/main; left alone")
        return
    if dry_run:
        print("DRY RUN uv.lock matches origin/main; would restore")
        return
    print(heal(repo, content))


def heal(repo, content):
    """Restore the merged lock, then fast-forward main so the new pin is in place.

    Restoring alone leaves the OLD pin in the work tree; the 03:00 run would read
    it, re-upgrade and rerun its claude -p eval every night until someone pulled.
    Only on main, only --ff-only: git refuses (and changes nothing) when local
    commits diverge or a dirty file would be overwritten. If it refuses, the
    merged lock goes back, so the old pin never sits in the tree.
    """
    git(repo, "restore", "--source=HEAD", "--staged", "--worktree", "--", LOCKFILE)
    branch = git(repo, "branch", "--show-current").stdout.decode().strip()
    if branch != "main":
        return "HEALED uv.lock matches origin/main; restored (not on main, no fast-forward)"
    merged = git(repo, "merge", "-q", "--ff-only", "origin/main", timeout=60,
                 allowed=(0, 1, 128))
    if merged.returncode != 0:
        (repo / LOCKFILE).write_bytes(content)
        return "OK uv.lock matches origin/main but fast-forward refused; left as it was"
    return "HEALED uv.lock matches origin/main; restored and fast-forwarded main"


def guarded(repo, action, dry_run, upstream_repo=None):
    """Run heal under state/uv-lock.lock unless the caller already holds it."""
    if action != "heal" or os.environ.get("UV_LOCK_HELD") == "1":
        return run(repo, action, dry_run, upstream_repo)
    guard = repo / LOCK_GUARD
    guard.parent.mkdir(exist_ok=True)
    with open(guard, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("SKIP uv.lock is being upgraded (lock held)")
            return None
        return run(repo, action, dry_run)


def _terminate(signum, _frame):
    # Default SIGTERM skips `finally`, leaving the temp worktree registered.
    raise SystemExit(128 + signum)


def main():
    signal.signal(signal.SIGTERM, _terminate)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("open", "heal"))
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--upstream-repo", metavar="OWNER/NAME", help="open the PR against upstream")
    args = parser.parse_args()
    if args.upstream_repo is not None and args.action != "open":
        parser.error("--upstream-repo requires open")
    try:
        guarded(args.repo, args.action, args.dry_run, args.upstream_repo)
    except Failure as exc:
        print(f"FAIL {exc}")
        return 1
    except OSError:
        print("FAIL could not access git or the lockfile")
        return 1
    except (ValueError, TypeError, KeyError, AttributeError):
        print("FAIL invalid remote, credential, or Gitea response")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
