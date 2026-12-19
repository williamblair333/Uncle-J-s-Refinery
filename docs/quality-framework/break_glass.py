#!/usr/bin/env python3
"""Break-glass merge helper for Gitea repos with branch protection."""

import argparse
from datetime import datetime, timezone
import fcntl
from fnmatch import fnmatchcase
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# FQDN switch (12-18): https through the home CA; the credential lookup keys on this host. GITEA_URL overrides.
DEFAULT_GITEA_URL = "https://gitea.home.arpa"
# Gitea names a Scoped Workflow's status "<source owner>/<source repo>: <workflow> / <job> (<event>)". A source marked
# Required is enforced outside branch protection (services/pull/commit_status.go IsPullCommitStatusPass ->
# EffectiveRequiredContexts), so relaxing the rule can't merge past it while that context isn't green.
SCOPED_CONTEXT = re.compile(r"^[^\s/:]+/[^\s:]+: ")
# Gitea's own reading of a status (modules/commitstatus CommitStatusStates.Combine): skipped passes, warning fails.
GREEN = ("success", "skipped")
FAILED = ("failure", "error", "warning")
SCOPED_HINT = ("required by a Scoped Workflow outside branch protection; options: owner unticks Required, "
               "or (William's decision) delete-rule route via gate_bootstrap")

RESTORE_KEYS = (
    "enable_push",
    "enable_push_whitelist",
    "push_whitelist_usernames",
    "push_whitelist_teams",
    "push_whitelist_deploy_keys",
    "enable_force_push",
    "enable_force_push_allowlist",
    "force_push_allowlist_usernames",
    "force_push_allowlist_teams",
    "force_push_allowlist_deploy_keys",
    "enable_merge_whitelist",
    "merge_whitelist_usernames",
    "merge_whitelist_teams",
    "enable_bypass_allowlist",
    "bypass_allowlist_usernames",
    "bypass_allowlist_teams",
    "enable_status_check",
    "status_check_contexts",
    "required_approvals",
    "enable_approvals_whitelist",
    "approvals_whitelist_username",
    "approvals_whitelist_teams",
    "block_on_rejected_reviews",
    "block_on_official_review_requests",
    "block_on_outdated_branch",
    "block_on_codeowner_reviews",
    "dismiss_stale_approvals",
    "ignore_stale_approvals",
    "require_signed_commits",
    "protected_file_patterns",
    "unprotected_file_patterns",
    "block_admin_merge_override",
    "priority",
)

_BASE_URL = DEFAULT_GITEA_URL
_TOKEN = ""
_CRED_USER = ""


def get_base_url() -> str:
    return os.environ.get("GITEA_URL", DEFAULT_GITEA_URL).rstrip("/")


def get_token(base_url: str) -> str:
    """Retrieve Gitea token via `git credential fill`. Never expose token in errors."""
    parsed = urllib.parse.urlparse(base_url)
    scheme = parsed.scheme
    host = parsed.netloc
    if not scheme or not host:
        raise RuntimeError("Invalid GITEA_URL: missing scheme or host")

    cred_input = f"protocol={scheme}\nhost={host}\n\n"
    try:
        proc = subprocess.run(
            ["git", "credential", "fill"],
            input=cred_input,
            text=True,
            capture_output=True,
            check=True,
        )
    except subprocess.SubprocessError as exc:
        raise RuntimeError(f"git credential fill failed (exit {getattr(exc, 'returncode', 'unknown')})") from None

    global _CRED_USER
    for line in proc.stdout.splitlines():
        if line.startswith("username="):
            _CRED_USER = line.split("=", 1)[1]
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            token = line.split("=", 1)[1]
            if token:
                return token
    raise RuntimeError("git credential fill did not return a password")


def api(method: str, path: str, body=None):
    """Perform an HTTP request to Gitea, returning (status, parsed_json_or_None)."""
    url = f"{_BASE_URL}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "Authorization": f"token {_TOKEN}",
        "Accept": "application/json",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, _parse_json_or_none(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return exc.code, _parse_json_or_none(raw)


def _parse_json_or_none(raw: str):
    if not raw or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _state_root() -> Path:
    return Path.home() / ".local" / "state" / "quality-framework"


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


_LOCK = None  # the open lock file: flock is held while this process lives


def _repo_lock(owner: str, repo: str):
    """One break-glass per repo at a time, from the rule read to the restore (12-18): two overlapping runs let the
    second save the first's relaxed rule as its "original" and restore protection off. Waits up to
    QF_BREAK_GLASS_LOCK_WAIT seconds (default 600); None when it can't get the lock."""
    root = _state_root()
    _ensure_private_dir(root)
    try:
        wait = float(os.environ.get("QF_BREAK_GLASS_LOCK_WAIT") or 600)
    except ValueError:
        wait = 600.0
    handle = open(root / f"break-glass-{owner}_{repo}.lock", "a")
    end = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            if time.monotonic() >= end:
                handle.close()
                return None
            time.sleep(1)


def _save_rule(owner: str, repo: str, pr_number: int, rule: dict) -> Path:
    root = _state_root()
    _ensure_private_dir(root)
    bg_dir = root / "break-glass"
    _ensure_private_dir(bg_dir)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    saved_path = bg_dir / f"{ts}-{owner}-{repo}-{pr_number}.json"
    fd = os.open(saved_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(rule, fh, indent=2)
            fh.write("\n")
    finally:
        os.chmod(saved_path, 0o600)
    return saved_path


def _append_log(entry: dict) -> None:
    root = _state_root()
    _ensure_private_dir(root)
    log_path = root / "break-glass.log"
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    finally:
        os.chmod(log_path, 0o600)


def _build_restore_body(saved_rule: dict) -> dict:
    return {k: saved_rule[k] for k in RESTORE_KEYS if k in saved_rule}


def _values_equal(a, b) -> bool:
    # Gitea returns null for a list it has never stored and [] once a PATCH has stored it: the same empty list.
    if a is None and b == [] or a == [] and b is None:
        return True
    if isinstance(a, list) and isinstance(b, list):
        try:
            return sorted(a) == sorted(b)
        except TypeError:
            return sorted(a, key=str) == sorted(b, key=str)
    return a == b


def _restore_and_verify(
    owner: str,
    repo: str,
    rule_name: str,
    saved_rule: dict,
    saved_path: Path,
) -> bool:
    encoded_rule = urllib.parse.quote(rule_name, safe="")
    bp_path = f"/api/v1/repos/{owner}/{repo}/branch_protections"
    patch_path = f"{bp_path}/{encoded_rule}"
    restore_body = _build_restore_body(saved_rule)

    patch_ok = False
    patch_status = None
    try:
        patch_status, _ = api("PATCH", patch_path, restore_body)
        patch_ok = 200 <= patch_status < 300
    except Exception as exc:
        print(f"RESTORE FAILED: PATCH error ({type(exc).__name__}); saved rule at {saved_path}", file=sys.stderr)
        return False

    try:
        get_status, rules = api("GET", bp_path)
    except Exception as exc:
        print(f"RESTORE FAILED: verify GET error ({type(exc).__name__}); saved rule at {saved_path}", file=sys.stderr)
        return False

    if not (200 <= get_status < 300) or not isinstance(rules, list):
        print(f"RESTORE FAILED: verify GET returned {get_status}; saved rule at {saved_path}", file=sys.stderr)
        return False

    current_rule = next((r for r in rules if isinstance(r, dict) and r.get("rule_name") == rule_name), None)
    if current_rule is None:
        print(f"RESTORE FAILED: rule {rule_name!r} missing after restore; saved rule at {saved_path}", file=sys.stderr)
        return False

    diff_keys = [
        k for k, expected in restore_body.items()
        if k not in current_rule or not _values_equal(expected, current_rule[k])
    ]

    if patch_ok and not diff_keys:
        print("RESTORED OK", file=sys.stderr)
        return True

    reasons = diff_keys if diff_keys else [f"PATCH HTTP {patch_status}"]
    print(f"RESTORE FAILED: {', '.join(reasons)}; saved rule at {saved_path}", file=sys.stderr)
    return False


def _read_statuses(owner: str, repo: str, head_sha: str):
    """Every latest status on the head, read page by page until an empty page (Gitea may cap the page size).

    Returns None after printing why. Drops Actions' "(workflow_dispatch)" statuses, as Gitea's merge check does.
    """
    statuses = {}
    for page in range(1, 22):
        path = f"/api/v1/repos/{owner}/{repo}/commits/{head_sha}/status?limit=50&page={page}"
        try:
            code, combined = api("GET", path)
        except Exception as exc:
            print(f"Failed to read the PR's statuses: {type(exc).__name__}", file=sys.stderr)
            return None
        if not (200 <= code < 300) or not isinstance(combined, dict):
            print(f"Failed to read the PR's statuses (HTTP {code})", file=sys.stderr)
            return None
        batch = [s for s in (combined.get("statuses") or [])
                 if isinstance(s, dict) and isinstance(s.get("context"), str)]
        if not batch:
            return [s for context, s in statuses.items() if not context.endswith(" (workflow_dispatch)")]
        for status in batch:
            statuses.setdefault(status["context"], status)
    print("Failed to read the PR's statuses (more than 20 pages)", file=sys.stderr)
    return None


def _glob_match(context: str, pattern: str) -> bool:
    """Gitea's status glob: '*' and '?' cross '/', and {a,b} lists alternatives (one level)."""
    if (start := pattern.find("{")) != -1 and (end := pattern.find("}", start)) != -1:
        return any(_glob_match(context, pattern[:start] + choice + pattern[end + 1:])
                   for choice in pattern[start + 1:end].split(","))
    return fnmatchcase(context, pattern)


def _env_scoped_required() -> list:
    """QF_SCOPED_REQUIRED: '<owner>=<glob>' entries separated by ';', the audit's --scoped-required form."""
    entries = []
    for item in os.environ.get("QF_SCOPED_REQUIRED", "").split(";"):
        if item.strip():
            entries.append(_scoped_requirement(item.strip()))
    return entries


def _scoped_requirement(value: str):
    owner, separator, pattern = value.partition("=")
    if not separator or not owner.strip() or not pattern.strip():
        raise argparse.ArgumentTypeError("expected <owner>=<glob>")
    return owner.strip(), pattern


def _parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Temporarily relax Gitea branch protection to merge a PR and restore it."
    )
    parser.add_argument("repo", help="Repository in <owner>/<repo> format")
    parser.add_argument("pr_number", type=int, help="Pull request number")
    parser.add_argument("reason", help="Reason for break-glass merge")
    parser.add_argument("--dry-run", action="store_true", help="Inspect and save rule without changing anything")
    parser.add_argument("--scoped-required", action="append", type=_scoped_requirement, default=[],
                        metavar="<owner>=<glob>",
                        help="a Required scoped status glob; repeatable")  # also: QF_SCOPED_REQUIRED, ';'-separated
    parser.add_argument("--head", metavar="SHA",
                        help="the approved head: refuse unless the PR's head is exactly this commit")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    global _BASE_URL, _TOKEN, _LOCK

    args = _parse_args(argv)
    parts = args.repo.split("/")
    if len(parts) != 2 or not parts[0] or not parts[1] or args.pr_number <= 0:
        print("Usage error: repo must be <owner>/<repo> and pr_number must be positive", file=sys.stderr)
        return 2
    owner, repo = parts
    pr_number = args.pr_number
    reason = args.reason
    try:
        env_scoped = _env_scoped_required()
    except argparse.ArgumentTypeError:
        print("Usage error: QF_SCOPED_REQUIRED takes '<owner>=<glob>' entries separated by ';' "
              "(use --scoped-required for a glob containing ';')", file=sys.stderr)
        return 2

    if _LOCK is not None:   # an earlier main() in this process (tests): flock is per open file, so release it first
        _LOCK.close()
    _LOCK = _repo_lock(owner, repo)
    if _LOCK is None:
        print(f"refused: another break-glass on {owner}/{repo} still holds the lock", file=sys.stderr)
        return 2

    _BASE_URL = get_base_url()
    try:
        _TOKEN = get_token(_BASE_URL)
    except Exception as exc:
        print(f"Precondition failed: {exc}", file=sys.stderr)
        return 2

    # Step 2: GET PR and user
    try:
        pr_status, pr_data = api("GET", f"/api/v1/repos/{owner}/{repo}/pulls/{pr_number}")
    except Exception as exc:
        print(f"Failed to fetch PR: {type(exc).__name__}", file=sys.stderr)
        return 2

    if not (200 <= pr_status < 300) or not isinstance(pr_data, dict):
        print(f"PR #{pr_number} not found or inaccessible (HTTP {pr_status})", file=sys.stderr)
        return 2

    if pr_data.get("state") != "open" or pr_data.get("merged") is True:
        print(f"PR #{pr_number} is not open and unmerged", file=sys.stderr)
        return 2

    base_ref = (pr_data.get("base") or {}).get("ref")
    head_sha = (pr_data.get("head") or {}).get("sha")
    if not base_ref or not head_sha:
        print(f"PR #{pr_number} missing base.ref or head.sha", file=sys.stderr)
        return 2
    if args.head is not None and head_sha != args.head:
        print(f"refused: PR #{pr_number} head is {head_sha[:12]}, not the approved {args.head[:12]}; "
              "get approval on the new head", file=sys.stderr)
        return 2

    try:
        user_status, user_data = api("GET", "/api/v1/user")
    except Exception as exc:
        print(f"Failed to fetch current user: {type(exc).__name__}", file=sys.stderr)
        return 2

    if 200 <= user_status < 300 and isinstance(user_data, dict) and user_data.get("login"):
        login = user_data["login"]
    elif _CRED_USER:
        # A token without read:user can't call /user; the credential helper's username names the same account.
        login = _CRED_USER
    else:
        print(f"Failed to resolve user login (HTTP {user_status})", file=sys.stderr)
        return 2

    # Step 3: GET branch_protections
    try:
        bp_status, rules = api("GET", f"/api/v1/repos/{owner}/{repo}/branch_protections")
    except Exception as exc:
        print(f"Failed to fetch branch protections: {type(exc).__name__}", file=sys.stderr)
        return 2

    if not (200 <= bp_status < 300) or not isinstance(rules, list):
        print(f"Failed to list branch protections (HTTP {bp_status})", file=sys.stderr)
        return 2

    saved_rule = next((r for r in rules if isinstance(r, dict) and r.get("rule_name") == base_ref), None)
    if saved_rule is None:
        print(f"no protection rule on {base_ref}; merge normally")
        return 2

    # Break-glass covers a missing check (runner down) or an approved protected-file change, never a failed one.
    required = (saved_rule.get("status_check_contexts") or []) if saved_rule.get("enable_status_check") else []
    known = [pattern for pattern_owner, pattern in args.scoped_required + env_scoped if pattern_owner == owner]
    statuses = _read_statuses(owner, repo, head_sha)
    if statuses is None:
        if required or known:
            return 2
        # Nothing required depends on the read (a protected-file-only merge): don't let it block the emergency path.
        print("warning: statuses unread; going on, as the rule requires none", file=sys.stderr)
        statuses = []
    failed = sorted({
        s["context"] for s in statuses
        if any(_glob_match(s["context"], pattern) for pattern in required) and s.get("status") in FAILED
    })
    if failed:
        print(f"refused: required check failed ({', '.join(failed)}); fix it in the PR or waive it", file=sys.stderr)
        return 2
    # A Required Scoped Workflow is enforced outside the rule, so relaxing the rule can't merge past it. Gitea needs
    # every required pattern matched by a status, all of them green; a missing status blocks as much as a red one.
    unmet = [pattern for pattern in known
             if not (matching := [s for s in statuses if _glob_match(s["context"], pattern)])
             or any(s.get("status") not in GREEN for s in matching)]
    if unmet:
        print(f"refused: {', '.join(unmet)}: {SCOPED_HINT}", file=sys.stderr)
        return 2
    # Not known to be Required, but named like a scoped workflow and not green: say so, then go on.
    looks_scoped = sorted({
        s["context"] for s in statuses
        if SCOPED_CONTEXT.match(s["context"]) and s.get("status") not in GREEN
        and not any(_glob_match(s["context"], pattern) for pattern in required + known)
    })
    if looks_scoped:
        print(f"warning: {', '.join(looks_scoped)} looks like a Scoped Workflow; if it is Required it is "
              f"{SCOPED_HINT}", file=sys.stderr)

    # Step 4: Save whole rule JSON
    saved_path = _save_rule(owner, repo, pr_number, saved_rule)
    print(saved_path)

    status_body = {
        "context": "break-glass",
        "state": "success",
        "description": f"{login}: {reason}"[:140],
    }
    relax_body = {
        "enable_status_check": False,
        "status_check_contexts": [],
        "protected_file_patterns": "",
    }
    # Pinned to the head read above: a push after that read gets 409 "head out of date", not merged (28.4.0, 12-18).
    merge_body = {"Do": "merge", "head_commit_id": head_sha, "MergeMessageField": "Merged-by: break_glass.py"}
    restore_body = _build_restore_body(saved_rule)

    if args.dry_run:
        print("DRY RUN - would send:")
        print(f"Step 5 POST /api/v1/repos/{owner}/{repo}/statuses/{head_sha}: {json.dumps(status_body)}")
        print(f"Step 6 PATCH /api/v1/repos/{owner}/{repo}/branch_protections/{base_ref}: {json.dumps(relax_body)}")
        print(f"Step 7 POST /api/v1/repos/{owner}/{repo}/pulls/{pr_number}/merge: {json.dumps(merge_body)}")
        print(f"Step 8 PATCH /api/v1/repos/{owner}/{repo}/branch_protections/{base_ref}: {json.dumps(restore_body)}")
        return 0

    # Step 5: Record the use BEFORE relaxing
    try:
        st_code, _ = api("POST", f"/api/v1/repos/{owner}/{repo}/statuses/{head_sha}", status_body)
    except Exception as exc:
        print(f"Failed to record break-glass status: {type(exc).__name__}", file=sys.stderr)
        return 2

    if not (200 <= st_code < 300):
        print(f"Failed to record break-glass status (HTTP {st_code})", file=sys.stderr)
        return 2

    # Steps 6-8: Relax, Merge, Restore in finally
    encoded_rule = urllib.parse.quote(base_ref, safe="")
    merged = False
    last_http_code = None
    last_message = ""
    restore_ok = False

    try:
        relax_code, relax_resp = api(
            "PATCH",
            f"/api/v1/repos/{owner}/{repo}/branch_protections/{encoded_rule}",
            relax_body,
        )
        last_http_code = relax_code
        if not (200 <= relax_code < 300):
            last_message = _extract_message(relax_resp)
        else:
            for attempt in range(6):
                try:
                    m_code, m_resp = api(
                        "POST",
                        f"/api/v1/repos/{owner}/{repo}/pulls/{pr_number}/merge",
                        merge_body,
                    )
                except Exception as exc:  # timeouts, URLError, a reply cut off mid-read (IncompleteRead), ...
                    # The merge may have landed even though no reply came back (PR #477, 2026-12-04):
                    # the PR itself is the authority, never the lost reply.
                    last_http_code = None
                    last_message = f"exception: {type(exc).__name__}"
                    # A client timeout can mean Gitea is still merging, so one immediate read isn't enough.
                    merged = _pr_merged_within(owner, repo, pr_number)
                    if merged:
                        last_message += "; PR read back as merged"
                    break
                last_http_code = m_code
                last_message = _extract_message(m_resp)
                if 200 <= m_code < 300:
                    merged = True
                    break
                # A refusal after an earlier POST can mean that POST merged it: re-read before deciding. Not on
                # the first attempt (nothing of ours can have landed yet), so the usual 405-while-the-relax-
                # settles path costs no extra request and doesn't keep protection relaxed any longer.
                if attempt > 0 and _pr_merged(owner, repo, pr_number):
                    merged = True
                    last_message += "; PR read back as merged"
                    break
                if m_code == 405 and attempt < 5:
                    time.sleep(2)
                    continue
                break
    except Exception as exc:
        last_message = f"exception: {type(exc).__name__}"
    finally:
        restore_ok = _restore_and_verify(owner, repo, base_ref, saved_rule, saved_path)
        _append_log(
            {
                "utc_time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "login": login,
                "repo": f"{owner}/{repo}",
                "pr": pr_number,
                "head_sha": head_sha,
                "reason": reason,
                "merge_result": {
                    "merged": merged,
                    "last_http_code": last_http_code,
                    "message": last_message,
                },
                "restore_ok": restore_ok,
                "saved_path": str(saved_path),
            }
        )

    if not restore_ok:
        return 3
    if merged:
        return 0
    if last_http_code == 409 and "head out of date" in last_message.lower():   # 409 also means a merge conflict
        print(f"not merged: the PR head moved after {head_sha[:12]} was read ({last_message}); "
              "get approval on the new head", file=sys.stderr)
    if last_http_code == 405 and "required status checks" in last_message:
        # The rule's own checks were off, so something outside it still gates the merge.
        print("not merged: likely " + SCOPED_HINT, file=sys.stderr)
    return 1


def _pr_merged(owner: str, repo: str, pr_number: int) -> bool:
    """Re-read the PR: True only when Gitea says merged. Any error reads as not merged."""
    try:
        code, pr = api("GET", f"/api/v1/repos/{owner}/{repo}/pulls/{pr_number}")
    except Exception:
        return False
    return 200 <= code < 300 and isinstance(pr, dict) and pr.get("merged") is True


MERGE_READBACK_TRIES = 3     # after a lost merge reply: read the PR up to 3 times ...
MERGE_READBACK_DELAY_S = 10  # ... 10 s apart, so the restore waits at most ~20 s plus the reads


def _pr_merged_within(owner: str, repo: str, pr_number: int) -> bool:
    """Poll _pr_merged a few times: True as soon as Gitea says merged, False after the last try."""
    for i in range(MERGE_READBACK_TRIES):
        if i:
            time.sleep(MERGE_READBACK_DELAY_S)
        if _pr_merged(owner, repo, pr_number):
            return True
    return False


def _extract_message(resp) -> str:
    if isinstance(resp, dict):
        return str(resp.get("message", ""))
    if resp is not None:
        return str(resp)
    return ""


if __name__ == "__main__":
    sys.exit(main())
