#!/usr/bin/env python3
"""Merge an exact-head-approved gate fix by briefly removing main's protection."""

import argparse
from datetime import datetime, timezone
import re
import sys
from urllib.parse import quote

import break_glass
from gates.common import paginated, repo_endpoint


MERGE_MARKER = "Merged-by: gate_bootstrap.py"
RULE_TIMESTAMPS = {"created_at", "updated_at"}


def get(path):
    status, data = break_glass.api("GET", path)
    if status != 200:
        raise RuntimeError(f"GET {path} returned HTTP {status}")
    return data


def approved(review, head):
    return (
        (review.get("user") or {}).get("login") == "bill"
        and review.get("state") == "APPROVED"
        and review.get("commit_id") == head
        and not review.get("stale")
        and not review.get("dismissed")
    )


def without_timestamps(rule):
    return {key: value for key, value in rule.items() if key not in RULE_TIMESTAMPS}


def restore(protections, rule, saved_path):
    try:
        status, _ = break_glass.api("POST", protections, rule)
        create_result = f"POST HTTP {status}"
    except Exception as exc:
        create_result = f"POST {type(exc).__name__}"

    try:
        current = without_timestamps(get(f"{protections}/main"))
    except Exception as exc:
        print(f"RESTORE FAILED: {create_result}; verify GET {type(exc).__name__}; "
              f"saved rule at {saved_path}", file=sys.stderr)
        return False

    differences = sorted(
        key for key in rule.keys() | current.keys()
        if key not in rule or key not in current or rule[key] != current[key]
    )
    if differences:
        print(f"RESTORE FAILED: {create_result}; fields differ: {', '.join(differences)}; "
              f"saved rule at {saved_path}", file=sys.stderr)
        return False

    print("RESTORED OK")
    return True


AGENT_USERS = {"agent"}


def running_user():
    """Login name of the effective uid (not $USER, which a caller can set)."""
    import pwd, os
    try:
        return pwd.getpwuid(os.geteuid()).pw_name
    except KeyError:
        return f"uid {os.geteuid()}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", metavar="<owner>/<repo>")
    parser.add_argument("pr", type=int)
    parser.add_argument("reason")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    # Break-glass is William's. The agent Unix user (where sessions run after the cutover) is refused
    # outright, even for a dry run, so a session can't rehearse or script it.
    if running_user() in AGENT_USERS:
        print(f"refusing: gate_bootstrap.py runs only as William, not as {running_user()!r}", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo) or args.pr <= 0 or not args.reason.strip():
        parser.error("provide <owner>/<repo>, a positive PR number and a reason")
    owner, repo = args.repo.split("/")
    if owner in (".", "..") or repo in (".", ".."):
        parser.error("invalid owner or repo name")

    endpoint = repo_endpoint(owner, repo)
    pull = f"{endpoint}/pulls/{args.pr}"
    protections = f"{endpoint}/branch_protections"
    try:
        break_glass._BASE_URL = break_glass.get_base_url()
        break_glass._CRED_USER = ""
        break_glass._TOKEN = break_glass.get_token(break_glass._BASE_URL)
        user_status, user = break_glass.api("GET", "/api/v1/user")
        login = user.get("login") if user_status == 200 and isinstance(user, dict) else break_glass._CRED_USER
        if login != "bill":
            print("Gate bootstrap requires William's credentials (bill).", file=sys.stderr)
            return 2

        pr = get(pull)
        head = (pr.get("head") or {}).get("sha")
        if pr.get("state") != "open" or pr.get("merged") or (pr.get("base") or {}).get("ref") != "main" or not head:
            print(f"PR #{args.pr} must be open, unmerged and targeting main, with a known head.", file=sys.stderr)
            return 2
        if not any(approved(review, head) for review in paginated(get, f"{pull}/reviews")):
            print(f"PR #{args.pr} has no active bill approval for {head}.", file=sys.stderr)
            return 2

        combined = get(f"{endpoint}/commits/{quote(head, safe='')}/status")
        print(f"Latest statuses on {head}:")
        for status in combined.get("statuses") or []:
            print(f"  {status['context']}: {status.get('status', status.get('state'))}")
        rule = get(f"{protections}/main")
        if (rule.get("rule_name") or rule.get("branch_name")) != "main":
            print("Expected an exact main protection rule.", file=sys.stderr)
            return 2
        saved_path = break_glass._save_rule(owner, repo, args.pr, rule)
    except Exception as exc:
        print(f"Precondition failed ({type(exc).__name__}).", file=sys.stderr)
        return 2

    print(f"Saved rule at {saved_path}")
    if not args.apply:
        try:
            print(f"DRY RUN: --apply would delete main's protection, merge PR #{args.pr} at {head}, "
                  "re-create and verify the rule, and append the break-glass log.")
        finally:
            saved_path.unlink()
        return 0

    restore_body = without_timestamps(rule)
    merge_body = {
        "Do": "merge",
        "head_commit_id": head,
        "MergeMessageField": f"{MERGE_MARKER}\nReason: {args.reason}",
    }
    merged = False
    merge_reply_lost = False
    # A lost DELETE reply may mean the rule was removed. Restore in that case, without merging.
    needs_restore = True
    try:
        code, _ = break_glass.api("DELETE", f"{protections}/main")
        if code != 204:
            needs_restore = False
            print(f"DELETE refused (HTTP {code}).", file=sys.stderr)
            return 2
        try:
            code, _ = break_glass.api("POST", f"{pull}/merge", merge_body)
            merged = 200 <= code < 300
            if not merged:
                print(f"Merge failed (HTTP {code}).", file=sys.stderr)
        except Exception as exc:
            merge_reply_lost = True
            print(f"Merge reply lost ({type(exc).__name__}).", file=sys.stderr)
    except Exception as exc:
        print(f"DELETE reply lost ({type(exc).__name__}).", file=sys.stderr)
    finally:
        if needs_restore:
            restored = restore(protections, restore_body, saved_path)
            if merge_reply_lost:
                merged = break_glass._pr_merged_within(owner, repo, args.pr)
            break_glass._append_log({
                "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "owner": owner,
                "repo": repo,
                "pr": args.pr,
                "head": head,
                "kind": "gate-bootstrap",
                "merged": merged,
                "rule_restored": restored,
                "reason": args.reason,
                "saved_rule": str(saved_path),
            })

    if not restored:
        return 3
    return 0 if merged else 1


if __name__ == "__main__":
    sys.exit(main())
