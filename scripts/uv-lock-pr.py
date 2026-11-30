#!/usr/bin/env python3
"""Publish the nightly uv.lock update for review, or heal it after merge."""

import argparse
from datetime import date
import http.client
import json
import os
from pathlib import Path
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen


BRANCH_PREFIX = "auto/uv-lock-"
LOCKFILE = "uv.lock"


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


def gitea_settings(repo):
    api = os.environ.get("GITEA_API")
    token = os.environ.get("GITEA_TOKEN")
    if not api or not token:
        origin = urlsplit(git(repo, "remote", "get-url", "origin").stdout.decode().strip())
        if origin.scheme not in ("http", "https") or not origin.hostname:
            raise Failure("origin must be an HTTP(S) URL or set GITEA_API and GITEA_TOKEN")
        host = origin.netloc.rsplit("@", 1)[-1]
        if not api:
            slug = origin.path.strip("/").removesuffix(".git")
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
        with urlopen(request, timeout=30) as response:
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


def push_lock(repo, content, base, branch, title):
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
        git(
            worktree, "push", "origin", f"HEAD:refs/heads/{branch}",
            timeout=30, failure="push rejected",
        )
    finally:
        if added:
            git(repo, "worktree", "remove", "--force", str(worktree))
        elif worktree.exists():
            worktree.rmdir()


def open_pr(repo, content, dry_run):
    api, token = gitea_settings(repo)
    prs = gitea_request(api, token, "?state=open&limit=50")
    if not isinstance(prs, list):
        raise Failure("invalid Gitea pull request list")
    pr = next((pr for pr in prs if pr["head"]["ref"].startswith(BRANCH_PREFIX)), None)
    today = date.today()
    title = f"chore(deps): uv.lock from auto-maintain {today}"
    if pr is not None:
        branch = pr["head"]["ref"]
        url = pr_url(pr)
        git(repo, "check-ref-format", f"refs/heads/{branch}")
        tracking_ref = f"refs/remotes/origin/{branch}"
        git(repo, "fetch", "-q", "origin", f"refs/heads/{branch}:{tracking_ref}", timeout=30)
        base = git(repo, "rev-parse", tracking_ref).stdout.decode().strip()
        if content == git(repo, "show", f"{base}:{LOCKFILE}").stdout:
            print(f"OK no lock change vs PR branch {url}")
            return
    else:
        branch = f"{BRANCH_PREFIX}{today:%Y%m%d}"
        base = "origin/main"

    if dry_run:
        if pr is None:
            print(f"DRY RUN would push {branch} and open a PR against main")
        else:
            print(f"DRY RUN would push {branch} and update {url}")
        return

    push_lock(repo, content, base, branch, title)
    if pr is not None:
        print(f"UPDATED {url}")
        return

    body = (
        "This uv.lock update came from the nightly auto-maintain upgrade. "
        "Merge it by hand once CI is green.\n\n"
        "After merge, `uv-lock-pr.py heal` runs during auto-maintain and at "
        "session start. It restores the main checkout's dirty uv.lock so pulls work."
    )
    created = gitea_request(
        api, token, "", {"title": title, "body": body, "head": branch, "base": "main"},
    )
    print(f"OPENED {pr_url(created)}")


def run(repo, action, dry_run):
    # Against HEAD, so a staged lock counts as changed too.
    if git(repo, "diff", "--quiet", "HEAD", "--", LOCKFILE, allowed=(0, 1)).returncode == 0:
        print("OK uv.lock clean")
        return
    git(repo, "fetch", "-q", "origin", "main", timeout=30)
    upstream = git(repo, "show", f"origin/main:{LOCKFILE}").stdout
    content = (repo / LOCKFILE).read_bytes()
    if action == "open":
        if content == upstream:
            print("OK uv.lock already on origin/main")
        else:
            open_pr(repo, content, dry_run)
    elif content != upstream:
        print("OK uv.lock differs from origin/main; left alone")
    elif dry_run:
        print("DRY RUN uv.lock matches origin/main; would restore")
    else:
        print(f"HEALED uv.lock matches origin/main; {heal(repo)}")


def heal(repo):
    """Restore the merged lock, then fast-forward main so the new pin is in place.

    Restoring alone leaves the OLD pin in the work tree; the 03:00 run would read
    it, re-upgrade and rerun its claude -p eval every night until someone pulled.
    Only on main, only --ff-only: git refuses (and changes nothing) when local
    commits diverge or a dirty file would be overwritten.
    """
    git(repo, "restore", "--source=HEAD", "--staged", "--worktree", "--", LOCKFILE)
    branch = git(repo, "branch", "--show-current").stdout.decode().strip()
    if branch != "main":
        return "restored (not on main, no fast-forward)"
    merged = git(repo, "merge", "-q", "--ff-only", "origin/main", timeout=60,
                 allowed=(0, 1, 128))
    if merged.returncode != 0:
        return "restored; fast-forward refused"
    return "restored and fast-forwarded main"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("open", "heal"))
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        run(args.repo, args.action, args.dry_run)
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
