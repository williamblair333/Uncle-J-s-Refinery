#!/usr/bin/env python3
"""Watch a protected PR until William approves it, wait for CI, then run break_glass.py.

A protected-path PR needs William's approval in the Gitea web page; the session that asked must be watching for it
(12-18 14:31: #809 waited until William had to say "done"). Approval is either:

- a review by the approver (default bill) whose latest non-comment review is APPROVED on the pinned head, not stale,
  not dismissed; or
- Gitea's "merge when checks succeed" scheduled by the approver after the head's last push and not cancelled since.
  Gitea 28.4.0 has no PR field for this; the timeline carries pull_scheduled_merge / pull_cancel_scheduled_merge and a
  push does not cancel a schedule (both checked on a real 28.4.0 container).

Then the head's combined status must be success; then break_glass.py runs with `--head` (it takes the per-repo lock
and merges only that commit) and a reason naming the approval. The head is pinned at start: any push, close, CI failure or the deadline ends the watch nonzero.
Every state change is one stdout line, so a Monitor can follow it. The token comes from git credential fill (or
GITEA_TOKEN) through gitea_pr.py and is never printed.

Exit codes: 0 merged (by break-glass, or found merged), 2 usage, 3 closed, 4 head moved or approval withdrawn,
5 CI failed, 6 deadline, 7 break-glass failed (says so loudly when protection was not restored), 8 Gitea auth/API
error, 9 merged but the merged head is not the approved one, 10 retired: no credential resolves, or it is not
bill's (after X3 no stored credential can lift protection; protected-path PRs merge with William's web Approve and
`bash ~/qfbg <owner>/<repo> <N> --head <sha>`).
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitea_pr  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
BREAK_GLASS = REPO_ROOT / "docs" / "quality-framework" / "break_glass.py"
DEFAULT_URL = "https://gitea.home.arpa"
CI_FAILED = ("failure", "error", "warning")
EXIT = {"merged": 0, "usage": 2, "closed": 3, "head_moved": 4, "ci_failed": 5, "deadline": 6,
        "break_glass": 7, "api": 8, "wrong_head": 9, "retired": 10}
RETIRED = ("approval-watch is retired at X3: it needs bill's stored Gitea credential, which X3 removes. "
           "Protected-path PR: William clicks Approve in the web page, then runs "
           "bash ~/qfbg {repo} {pr} --head <the approved sha>")


class Stop(Exception):
    def __init__(self, kind: str, why: str):
        super().__init__(why)
        self.kind = kind


def say(line: str) -> None:
    print(gitea_pr._redact(f"approval-watch: {line}"), flush=True)


class Gitea:
    def __init__(self, base: str, repo: str, token: str):
        self.base, self.repo, self.token = base, repo, token

    def get(self, path: str, shape=dict):
        full = f"/api/v1/repos/{self.repo}{path}"
        code, data, _ = gitea_pr.api_request(self.base, self.token, "GET", full, allow_error_status=True)
        if code in (401, 403):
            raise gitea_pr.GiteaAuthError(code, full)
        if code >= 500 or code == 429:   # a proxy 502 while Gitea restarts must not end a 6-hour watch
            raise gitea_pr.GiteaTransientError(f"HTTP {code} on {full}")
        if not 200 <= code < 300:
            raise gitea_pr.GiteaAPIError(f"HTTP {code} on {full}")
        if data is None:
            data = shape()
        if not isinstance(data, shape):
            raise Stop("api", f"{full}: expected a JSON {shape.__name__}")
        return data

    def pages(self, path: str) -> list:
        out, page = [], 1
        while True:
            chunk = self.get(f"{path}?page={page}&limit=50", shape=list)
            if not chunk:
                return out
            if not all(isinstance(item, dict) for item in chunk):
                raise Stop("api", f"{path}: expected a list of objects")
            out.extend(chunk)
            page += 1
            if page > 200:
                raise Stop("api", f"{path}: more than 200 pages")


def _last_decisive(reviews: list, approver: str) -> dict | None:
    mine = [r for r in reviews if (r.get("user") or {}).get("login") == approver
            and r.get("state") in ("APPROVED", "REQUEST_CHANGES")]
    return max(mine, key=lambda r: r.get("id") or 0) if mine else None


def changes_requested(reviews: list, approver: str) -> bool:
    """The approver's latest decisive review asks for changes: that vetoes a standing auto-merge schedule too."""
    last = _last_decisive(reviews, approver)
    return bool(last and last.get("state") == "REQUEST_CHANGES" and not last.get("dismissed"))


def review_approval(reviews: list, approver: str, head: str) -> str | None:
    """The approver's latest decisive review, if it approves `head` and still counts."""
    last = _last_decisive(reviews, approver)
    if not last:
        return None
    if (last.get("state") == "APPROVED" and last.get("commit_id") == head
            and not last.get("stale") and not last.get("dismissed")):
        return f"review {last.get('id')} APPROVED by {approver} at {last.get('submitted_at')}"
    return None


def _pushed(comment: dict) -> list:
    try:
        ids = json.loads(comment.get("body") or "{}").get("commit_ids")
    except (ValueError, AttributeError):
        return []
    return ids if isinstance(ids, list) else []


def scheduled_merge(timeline: list, approver: str, head: str) -> str | None:
    """An auto-merge schedule by the approver that is newer than the last push and not cancelled since.

    Order is the timeline id, not created_at: a push and a schedule can share one second. The last push entry must
    carry `head`: Gitea writes push entries after the head moves, so a schedule seen in that gap would otherwise
    cover a head nobody looked at (fails closed until the entry lands)."""
    ordered = sorted(timeline, key=lambda c: c.get("id") or 0)
    last_push = last_cancel = last_sched = -1
    pushed: list = []
    when = None
    for i, c in enumerate(ordered):
        kind = c.get("type")
        if kind == "pull_push":
            last_push, pushed = i, _pushed(c)
        elif kind == "pull_cancel_scheduled_merge":
            last_cancel = i
        elif kind == "pull_scheduled_merge" and (c.get("user") or {}).get("login") == approver:
            last_sched, when = i, c.get("created_at")
    if last_sched > last_push and last_sched > last_cancel and head in pushed:
        return f"auto-merge scheduled by {approver} at {when}"
    return None


def pr_state(g: Gitea, pr: int, head: str) -> dict:
    data = g.get(f"/pulls/{pr}") or {}
    if data.get("merged"):
        raise Stop("merged", f"PR {pr} is already merged")
    if data.get("state") != "open":
        raise Stop("closed", f"PR {pr} is {data.get('state')}")
    now = (data.get("head") or {}).get("sha")
    if now != head:
        raise Stop("head_moved", f"head moved {head[:12]} -> {str(now)[:12]}: ask for approval again")
    return data


def approval(g: Gitea, pr: int, head: str, approver: str) -> str | None:
    reviews = g.pages(f"/pulls/{pr}/reviews")
    if changes_requested(reviews, approver):
        return None
    return (review_approval(reviews, approver, head)
            or scheduled_merge(g.pages(f"/issues/{pr}/timeline"), approver, head))


def ci_state(g: Gitea, head: str) -> str:
    data = g.get(f"/commits/{head}/status") or {}
    if not data.get("statuses"):
        return "pending"
    return data.get("state") or "pending"


def watch(args, g: Gitea, sleep=time.sleep, clock=time.monotonic) -> int:
    end = clock() + args.deadline_min * 60
    head = args.head or ((g.get(f"/pulls/{args.pr}") or {}).get("head") or {}).get("sha")
    if not head:
        raise Stop("api", f"PR {args.pr}: no head sha")
    say(f"{args.repo}#{args.pr} head {head[:12]}: waiting for {args.approver}'s approval "
        f"(review or auto-merge), deadline {args.deadline_min:g} min")
    seen = None
    while True:
        how = state = None
        try:
            pr_state(g, args.pr, head)
            how = approval(g, args.pr, head, args.approver)
            state = ci_state(g, head) if how else None
            now = (how, state)
            if now != seen:
                say(f"approved: {how}; CI {state}" if how else "not approved yet")
                seen = now
        except (gitea_pr.GiteaTransientError, ValueError) as e:   # ValueError: a 200 with a non-JSON (proxy) page
            say(f"Gitea unreachable ({type(e).__name__}: {e}); retrying")
            seen = None
        if how and state in CI_FAILED:
            raise Stop("ci_failed", f"CI {state} on {head[:12]}")
        if how and state == "success":
            return merge(args, g, head)
        if clock() >= end:
            raise Stop("deadline", f"no approval + green CI within {args.deadline_min:g} min")
        sleep(args.interval)


def merge(args, g: Gitea, head: str) -> int:
    # break_glass.py holds the per-repo lock from its rule read to the restore and merges only `--head` (pinned
    # with head_commit_id), so no lock here: a parent flock on the same repo would deadlock the child.
    pr_state(g, args.pr, head)  # re-read just before: merged elsewhere, closed or pushed meanwhile
    how = approval(g, args.pr, head, args.approver)
    if not how:
        raise Stop("head_moved", "approval withdrawn before break-glass")
    if ci_state(g, head) != "success":
        raise Stop("ci_failed", "CI no longer green before break-glass")
    reason = f"William approved {args.repo}#{args.pr} head {head[:12]} ({how}); CI green; via approval-watch"
    if args.dry_run:
        say(f"dry run: would run break_glass.py {args.repo} {args.pr} '{reason}' --head {head}")
        return 0
    env = dict(os.environ, GITEA_URL=g.base)
    say(f"running break_glass.py: {reason}")
    rc = subprocess.run([sys.executable, str(BREAK_GLASS), args.repo, str(args.pr), reason, "--head", head],
                        env=env).returncode
    if rc == 3:
        raise Stop("break_glass", "break_glass.py exited 3: BRANCH PROTECTION NOT RESTORED - restore it now")
    if rc != 0:
        raise Stop("break_glass", f"break_glass.py exited {rc}")
    # Belt and braces: break_glass.py pins the head, so this only fires if that pin is ever lost.
    try:
        merged = g.get(f"/pulls/{args.pr}")
    except (gitea_pr.GiteaAPIError, ValueError) as e:
        say(f"MERGED {args.repo}#{args.pr} by break-glass; head check unavailable ({type(e).__name__}): "
            f"confirm the merged head is {head[:12]}")
        return 0
    if ((merged.get("head") or {}).get("sha")) != head:
        raise Stop("wrong_head", f"MERGED A DIFFERENT HEAD than the approved {head[:12]}: "
                                 f"{str((merged.get('head') or {}).get('sha'))[:12]} - check it now")
    say(f"MERGED {args.repo}#{args.pr} by break-glass")
    return 0


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("repo", help="owner/repo")
    p.add_argument("pr", type=int)
    p.add_argument("--approver", default="bill")
    p.add_argument("--head", help="pin this head sha (default: the PR's head now)")
    p.add_argument("--deadline-min", type=float, default=360)
    p.add_argument("--interval", type=float, default=30)
    p.add_argument("--dry-run", action="store_true", help="stop before break_glass.py")
    args = p.parse_args(argv)
    if args.repo.count("/") != 1:
        p.error("repo must be owner/repo")
    return args


def main(argv=None) -> int:
    args = parse(argv)
    base = (os.environ.get("GITEA_URL") or DEFAULT_URL).rstrip("/")
    try:
        token = gitea_pr.resolve_token(base)
    except gitea_pr.GiteaAPIError:
        say("STOP: " + RETIRED.format(repo=args.repo, pr=args.pr))
        return EXIT["retired"]
    try:
        # After X3 a session's credential is agent-bot's, which can't lift protection: refuse up front instead of
        # watching for hours and failing in break_glass. A 403 here (a token without read:user) keeps today's path.
        code, me, _ = gitea_pr.api_request(base, token, "GET", "/api/v1/user", allow_error_status=True)
        if code == 200 and isinstance(me, dict) and me.get("login") != "bill":
            say("STOP: " + RETIRED.format(repo=args.repo, pr=args.pr) + f" (credential is {me.get('login')!r})")
            return EXIT["retired"]
        g = Gitea(base, args.repo, token)
        return watch(args, g)
    except Stop as stop:
        say(("DONE: " if stop.kind == "merged" else "STOP: ") + str(stop))
        return EXIT[stop.kind]
    except gitea_pr.GiteaAPIError as e:
        say(f"STOP: Gitea error: {e}")
        return EXIT["api"]


if __name__ == "__main__":
    sys.exit(main())
