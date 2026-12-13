#!/usr/bin/env python3
"""Merge an exact-head-approved gate fix by briefly removing main's protection."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import signal
import sys
from time import sleep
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


def rule_differences(saved, current):
    return sorted(
        key for key in saved.keys() | current.keys()
        if key not in saved or key not in current or saved[key] != current[key]
    )


def restore(protections, rule, *, pause):
    rule_path = f"{protections}/main"
    for delay in (0, 0.5, 1, 2):
        if delay:
            pause(delay)
        try:
            status, _ = break_glass.api("POST", protections, rule)
            create_result = f"POST HTTP {status}"
        except Exception as exc:
            create_result = f"POST {type(exc).__name__}"
        try:
            current = without_timestamps(get(rule_path))
            break
        except Exception as exc:
            verify_error = type(exc).__name__
    else:
        print(f"RESTORE FAILED: {create_result}; verify GET {verify_error}", file=sys.stderr)
        return False

    differences = rule_differences(rule, current)
    patch = {key: rule[key] for key in differences if key in rule and key in break_glass.RESTORE_KEYS}
    if patch:
        try:
            break_glass.api("PATCH", rule_path, patch)
        except Exception as exc:
            print(f"PATCH reply lost ({type(exc).__name__}).", file=sys.stderr)
        try:
            differences = rule_differences(rule, without_timestamps(get(rule_path)))
        except Exception as exc:
            print(f"RESTORE FAILED: verify GET {type(exc).__name__}", file=sys.stderr)
            return False

    if differences:
        print(f"RESTORE FAILED: fields differ: {', '.join(differences)}", file=sys.stderr)
        return False
    print("RESTORED OK", flush=True)
    return True


@contextmanager
def defer_signals():
    signals = (signal.SIGINT, signal.SIGTERM)
    received = []
    # Keep handlers installed while unblocking so pending signals produce a controlled exit.
    handlers = {sig: signal.signal(sig, lambda signum, frame: received.append(signum))
                for sig in signals}
    mask = getattr(signal, "pthread_sigmask", None)
    try:
        previous = mask(signal.SIG_BLOCK, signals) if mask else None
        try:
            yield received
        finally:
            if mask:
                mask(signal.SIG_SETMASK, previous)
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def william_uid():
    configured = os.environ.get("QF_WILLIAM_UID")
    if configured is None:
        return os.stat(Path(__file__).resolve().parents[2] / ".git").st_uid
    if not re.fullmatch(r"[0-9]+", configured):
        raise ValueError("QF_WILLIAM_UID must contain only digits")
    return int(configured)


def running_user():
    """Login name of the effective uid (not $USER, which a caller can set)."""
    import pwd
    try:
        return pwd.getpwuid(os.geteuid()).pw_name
    except KeyError:
        return f"uid {os.geteuid()}"


def main(argv=None, *, pause=sleep):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", metavar="<owner>/<repo>")
    parser.add_argument("pr", type=int)
    parser.add_argument("reason")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        allowed = running_user() != "agent" and os.geteuid() == william_uid()
    except (OSError, ValueError) as exc:
        print(f"Cannot determine William's uid ({type(exc).__name__}).", file=sys.stderr)
        return 2
    if not allowed:
        print("Refusing: gate_bootstrap.py runs only as William.", file=sys.stderr)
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

    try:
        print(f"Saved rule at {saved_path}")
        if not args.apply:
            try:
                print(f"DRY RUN: --apply would delete main's protection, merge PR #{args.pr} at {head}, "
                      "re-create and verify the rule, and append the break-glass log.")
            finally:
                saved_path.unlink()
            return 0

        with defer_signals() as received:
            result = apply_bootstrap(owner, repo, args, head, pull, protections, rule, saved_path, pause)
        if received and result != 3:
            return 128 + received[0]
        return result
    finally:
        print(f"restore by hand: PATCH {protections}/main or POST {protections} with {saved_path}",
              file=sys.stderr, flush=True)
        print(f"Web UI: {break_glass._BASE_URL}/{args.repo}/settings/branches (Settings → Branches)",
              file=sys.stderr, flush=True)


def apply_bootstrap(owner, repo, args, head, pull, protections, rule, saved_path, pause):
    restore_body = without_timestamps(rule)
    merge_body = {
        "Do": "merge",
        "head_commit_id": head,
        "MergeMessageField": f"{MERGE_MARKER}\nReason: {args.reason}",
    }
    merged = False
    merge_reply_lost = False
    needs_restore = True
    try:
        code, _ = break_glass.api("DELETE", f"{protections}/main")
        if code != 204:
            print(f"DELETE returned HTTP {code}.", file=sys.stderr)
            try:
                needs_restore = get(f"{protections}/main") != rule
            except Exception:
                # An absent or unreadable rule needs recovery without attempting the merge.
                pass
            if not needs_restore:
                return 2
        else:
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
            restored = restore(protections, restore_body, pause=pause)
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
