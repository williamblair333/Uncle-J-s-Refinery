#!/usr/bin/env python3
"""Standard-library CLI for Gitea pull request workflows."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, TypeVar

GATE_PATH_PATTERNS: tuple[str, ...] = (
    "install.sh",
    "install-*.sh",
    "prerequisites.sh",
    "verify.sh",
    "finish-install.sh",
    "features/*/install.sh",
    "hooks/**",
    "features/*/hooks/**",
    ".claude/settings*.json",
    "**/settings*.json",
)


class GiteaAPIError(RuntimeError):
    """Error raised for Gitea API failures without leaking credentials."""


class GiteaTransientError(GiteaAPIError):
    """No answer at all due to a timeout or connection error."""


class GiteaAuthError(GiteaAPIError):
    """Gitea refused the supplied credentials."""

    def __init__(self, code: int, path: str) -> None:
        super().__init__(f"HTTP {code} on {path}")
        self.code = code
        self.path = path


def _parse_remote_url(remote_url: str) -> tuple[str, str]:
    """Derive (base_url, owner/repo) from a git remote origin URL."""
    url = remote_url.strip()
    scp_match = re.match(r"^(?:[^@]+@)?([^:/]+):(.+)$", url)
    if "://" not in url and scp_match:
        host = scp_match.group(1)
        path = scp_match.group(2)
        repo = path.lstrip("/").removesuffix(".git")
        return f"https://{host}", repo

    parsed = urllib.parse.urlparse(url)
    host_port = parsed.netloc.rsplit("@", 1)[-1]
    scheme = "https" if parsed.scheme in ("ssh", "git+ssh", "") else parsed.scheme
    if parsed.scheme in ("ssh", "git+ssh") and ":" in host_port:
        host_port = host_port.split(":", 1)[0]
    base_url = f"{scheme}://{host_port}"
    repo = parsed.path.lstrip("/").removesuffix(".git")
    return base_url, repo


def _git_origin_url() -> str:
    """Read origin remote URL from git in the current directory."""
    proc = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise GiteaAPIError("unable to determine Gitea URL/repo from git remote origin")
    return proc.stdout.strip()


def resolve_base_and_repo(repo_arg: str | None) -> tuple[str, str]:
    """Resolve Gitea base URL and owner/repo from env, args, or git origin."""
    env_url = os.environ.get("GITEA_URL", "").strip().rstrip("/")
    env_repo = os.environ.get("GITEA_REPO", "").strip()
    repo = (repo_arg or env_repo).strip()

    if env_url and repo:
        return env_url, repo

    derived_url, derived_repo = _parse_remote_url(_git_origin_url())
    return env_url or derived_url.rstrip("/"), repo or derived_repo


def resolve_token(base_url: str) -> str:
    """Resolve Gitea API token from GITEA_TOKEN or git credential fill."""
    token = os.environ.get("GITEA_TOKEN", "").strip()
    if token:
        return token

    parsed = urllib.parse.urlparse(base_url)
    host = parsed.netloc.rsplit("@", 1)[-1]
    cred_input = f"protocol={parsed.scheme}\nhost={host}\n\n"
    proc = subprocess.run(
        ["git", "credential", "fill"],
        input=cred_input,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            if line.startswith("password="):
                val = line[len("password="):].strip()
                if val:
                    return val
    raise GiteaAPIError("Gitea token not found in GITEA_TOKEN or git credential fill")


def api_request(
    base_url: str,
    token: str,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    allow_error_status: bool = False,
) -> tuple[int, Any, str]:
    """Perform a Gitea API request and return (status_code, json_data, raw_body)."""
    url = f"{base_url.rstrip('/')}{path}"
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/json",
    }
    data: bytes | None = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    timeout = float(os.environ.get("GITEA_TIMEOUT") or 60)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else None
            return resp.status, parsed, raw
    except urllib.error.HTTPError as exc:
        if not allow_error_status and exc.code in (401, 403):
            exc.close()
            raise GiteaAuthError(exc.code, path) from None
        raw = exc.read().decode("utf-8", errors="replace")
        if allow_error_status:
            parsed = None
            if raw.strip():
                try:
                    parsed = json.loads(raw)
                except json.JSONDecodeError:
                    parsed = None
            return exc.code, parsed, raw
        raise GiteaAPIError(f"HTTP {exc.code} on {path}") from None
    except urllib.error.URLError as exc:
        raise GiteaTransientError(f"request failed on {path}: {exc.reason}") from None
    except OSError as exc:
        # A timeout while reading the reply is a bare TimeoutError, not a URLError (seen live 2026-12-06 on
        # the compare call). Name the type only.
        raise GiteaTransientError(f"request failed on {path}: {type(exc).__name__}") from None


def _get_pr(base_url: str, token: str, repo: str, pr: str) -> dict[str, Any]:
    """Fetch a pull request JSON object."""
    _, data, _ = api_request(base_url, token, "GET", f"/api/v1/repos/{repo}/pulls/{pr}")
    if not isinstance(data, dict):
        raise GiteaAPIError(f"unexpected response on /api/v1/repos/{repo}/pulls/{pr}")
    return data


def _get_commit_status(base_url: str, token: str, repo: str, sha: str) -> str:
    """Fetch combined commit status state string."""
    _, data, _ = api_request(base_url, token, "GET", f"/api/v1/repos/{repo}/commits/{sha}/status")
    if not isinstance(data, dict):
        return ""
    return str(data.get("state") or "")


def _attempt_merge(base_url: str, token: str, repo: str, pr: str, sha: str) -> int:
    """POST merge for a PR pinned to sha; verify real merge on non-200."""
    retries = 0
    try:
        while True:
            try:
                code, data, raw = api_request(
                    base_url,
                    token,
                    "POST",
                    f"/api/v1/repos/{repo}/pulls/{pr}/merge",
                    payload={"Do": "merge", "head_commit_id": sha},
                    allow_error_status=True,
                )
            except GiteaTransientError as exc:
                # The POST may have gone through. Re-read before deciding.
                print(f"merge request got no answer ({exc}); re-reading PR #{pr}")
                return _merged_after_lost_reply(base_url, token, repo, pr)
            if code == 200:
                print(f"merged PR #{pr}")
                return 0
            if code in (401, 403):
                print(f"merge failed: HTTP {code}")
                return 1

            message = data.get("message") if isinstance(data, dict) else None
            busy = code == 405 and isinstance(message, str) and "try again later" in message.casefold()
            if not busy:
                print(f"merge failed: HTTP {code} {raw.replace(token, '[redacted]')}".strip())

            pr_after = _get_pr(base_url, token, repo, pr)
            if pr_after.get("merged") is True and (busy or pr_after.get("state") == "closed"):
                print(f"merge landed despite Gitea's busy reply for PR #{pr}" if busy else "already merged")
                return 0
            if not busy:
                return 1
            if pr_after.get("state") != "open":
                print(f"STOP: PR #{pr} closed without merging after Gitea's busy reply")
                return 1
            if (pr_after.get("head") or {}).get("sha") != sha:
                print(f"STOP: PR #{pr} head changed after Gitea's busy reply")
                return 1
            if retries == 3:
                print("STOP: Gitea still busy after 3 retries")
                return 1
            time.sleep(float(os.environ.get("GITEA_BUSY_PAUSE") or 15))
            retries += 1
    finally:
        if retries:
            print(f"merge retried {retries} time(s) after Gitea said try again later")


def _match_gate_pattern(path: str, pattern: str) -> bool:
    """Match a git-relative POSIX path against a gate glob pattern."""
    parts = pattern.split("/")
    regex_parts: list[str] = ["^"]
    for idx, part in enumerate(parts):
        if part == "**":
            if idx == 0 and len(parts) > 1:
                regex_parts.append("(?:.+/)?")
            elif idx == len(parts) - 1:
                regex_parts.append("/.*" if idx > 0 else ".*")
            else:
                regex_parts.append("(?:/.+)?")
        else:
            if idx > 0 and parts[idx - 1] != "**":
                regex_parts.append("/")
            seg = "".join("[^/]*" if ch == "*" else re.escape(ch) for ch in part)
            regex_parts.append(seg)
    regex_parts.append("$")
    return re.match("".join(regex_parts), path) is not None


def _check_clean_machine_gate(base: str) -> tuple[bool, str]:
    """Enforce clean-machine gate on PRs touching install/hook/settings files.

    Returns (allowed, body_suffix). Fails closed if git commands fail.
    """
    top_proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if top_proc.returncode != 0 or not top_proc.stdout.strip():
        print("refusing: unable to determine git repo root for clean-machine gate")
        return False, ""
    repo_root = top_proc.stdout.strip()

    head_proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if head_proc.returncode != 0 or not head_proc.stdout.strip():
        print("refusing: unable to determine git HEAD for clean-machine gate")
        return False, ""
    head_sha = head_proc.stdout.strip()
    short_sha = head_sha[:7]

    diff_proc = subprocess.run(
        ["git", "diff", "--name-only", f"origin/{base}...HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if diff_proc.returncode != 0:
        detail = diff_proc.stderr.strip() or f"exit {diff_proc.returncode}"
        print(f"refusing: git diff against origin/{base}...HEAD failed ({detail})")
        return False, ""

    changed = [line.strip() for line in diff_proc.stdout.splitlines() if line.strip()]
    matching = [
        path for path in changed
        if any(_match_gate_pattern(path, pat) for pat in GATE_PATH_PATTERNS)
    ]
    if not matching:
        return True, ""

    report_path = Path(repo_root) / ".first-run-gate" / "report.json"
    gate_passed = False
    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
            if (
                isinstance(report, dict)
                and report.get("state") == "pass"
                and report.get("git_head") == head_sha
            ):
                gate_passed = True
        except (OSError, json.JSONDecodeError, ValueError):
            gate_passed = False

    if gate_passed:
        return True, ""

    if os.environ.get("GITEA_PR_GATE_OVERRIDE", "") == "1":
        suffix = (
            f"\n\n> Opened with GITEA_PR_GATE_OVERRIDE=1: no clean-machine gate pass "
            f"for {short_sha} (changes install/hook/settings files)."
        )
        return True, suffix

    if len(matching) <= 5:
        names_preview = ", ".join(matching)
    else:
        names_preview = ", ".join(matching[:5]) + f", +{len(matching) - 5} more"
    print(
        f"refusing: this branch changes install, hook or settings files ({names_preview}) "
        f"and has no passing clean-machine gate for {short_sha}. "
        f"Run: python3 features/product-quality/first_run_gate.py . (or just install-gate), "
        f"then open again."
    )
    return False, ""


def cmd_open(args: argparse.Namespace, base_url: str, repo: str, token: str) -> int:
    """Open a new pull request after checking gate, compare commits, and duplicates."""
    allowed, body_suffix = _check_clean_machine_gate(args.base)
    if not allowed:
        return 1

    base_q = urllib.parse.quote(args.base, safe="")
    head_q = urllib.parse.quote(args.head, safe="")
    _, compare_data, _ = api_request(
        base_url,
        token,
        "GET",
        f"/api/v1/repos/{repo}/compare/{base_q}...{head_q}",
    )
    total_commits = compare_data.get("total_commits") if isinstance(compare_data, dict) else None
    if not total_commits:
        print(f"no commits ahead of {args.base}: refusing an empty PR")
        return 1

    _, open_pulls, _ = api_request(
        base_url,
        token,
        "GET",
        f"/api/v1/repos/{repo}/pulls?state=open",
    )
    if isinstance(open_pulls, list):
        for pr in open_pulls:
            if isinstance(pr, dict) and pr.get("head", {}).get("ref") == args.head:
                num = pr.get("number", "?")
                print(f"open PR already exists for head {args.head} (#{num})")
                return 1

    if args.body_file is not None:
        with open(args.body_file, "r", encoding="utf-8") as fh:
            body = fh.read()
    else:
        body = args.body
    if body_suffix:
        body += body_suffix

    _, created, _ = api_request(
        base_url,
        token,
        "POST",
        f"/api/v1/repos/{repo}/pulls",
        payload={
            "head": args.head,
            "base": args.base,
            "title": args.title,
            "body": body,
        },
    )
    number = created.get("number") if isinstance(created, dict) else None
    if number is None:
        raise GiteaAPIError(f"missing PR number on /api/v1/repos/{repo}/pulls")
    print(f"opened PR #{number}")
    return 0


REREAD_ATTEMPTS = 5
REREAD_PAUSE = float(os.environ.get("GITEA_REREAD_PAUSE") or 5)


def _merged_after_lost_reply(base_url: str, token: str, repo: str, pr: str) -> int:
    """After a merge POST with no reply: 0 if the PR reads back merged, 1 if it reads back open and unmerged.
    The read-back itself retries transient errors a few times; if it never answers, say so and fail."""
    for attempt in range(1, REREAD_ATTEMPTS + 1):
        try:
            pr_after = _get_pr(base_url, token, repo, pr)
        except GiteaTransientError as exc:
            print(f"re-read {attempt}/{REREAD_ATTEMPTS} got no answer ({exc})")
            if attempt < REREAD_ATTEMPTS:
                time.sleep(REREAD_PAUSE)
            continue
        if pr_after.get("merged") is True:
            print(f"merged PR #{pr} (confirmed by re-read after the merge request got no answer)")
            return 0
        print(f"PR #{pr} is {pr_after.get('state')} and not merged after the merge request got no answer")
        return 1
    print(f"UNKNOWN: could not read PR #{pr} back after the merge request; check it before retrying")
    return 1


def _note_retries(count: int) -> None:
    if count:
        print(f"{count} transient read error(s) retried while waiting")


ReadResult = TypeVar("ReadResult")


class _WaitingReads:
    def __init__(self, base_url: str, repo: str, token: str) -> None:
        self.base_url = base_url
        self.repo = repo
        self.token = token
        self.refresh_counts: dict[int, int] = {}

    def read(self, fetch: Callable[[str, str, str, str], ReadResult], ref: str) -> ReadResult:
        try:
            return fetch(self.base_url, self.token, self.repo, ref)
        except GiteaAuthError as exc:
            self.token = resolve_token(self.base_url)
            count = self.refresh_counts.get(exc.code, 0) + 1
            self.refresh_counts[exc.code] = count
            print(f"{count} token refresh(es) after HTTP {exc.code}")

        try:
            return fetch(self.base_url, self.token, self.repo, ref)
        except GiteaAuthError as exc:
            raise GiteaAPIError(
                f"STOP: Gitea refused the token twice (HTTP {exc.code}) on {exc.path}; "
                "check `git credential fill` / GITEA_TOKEN"
            ) from None


def cmd_merge(args: argparse.Namespace, base_url: str, repo: str, token: str) -> int:
    """Merge a PR if CI is success or empty, verifying HTTP 200."""
    pr_data = _get_pr(base_url, token, repo, str(args.pr))
    sha = pr_data.get("head", {}).get("sha", "")
    if not sha:
        print(f"STOP: missing head.sha for PR #{args.pr}")
        return 1

    ci_state = _get_commit_status(base_url, token, repo, sha)
    if ci_state not in ("success", ""):
        print(f"STOP: CI state is {ci_state}")
        return 1

    return _attempt_merge(base_url, token, repo, str(args.pr), sha)


def cmd_merge_when_ready(args: argparse.Namespace, base_url: str, repo: str, token: str) -> int:
    """Poll each PR until mergeable and CI success, then merge in order. A read that gets no answer while waiting
    (timeout, connection error) is retried until the deadline and counted; the merge POST is never retried blind."""
    reads = _WaitingReads(base_url, repo, token)
    retries = 0
    for pr in args.prs:
        pr_str = str(pr)
        end_time = time.monotonic() + args.deadline
        while True:
            try:
                pr_data = reads.read(_get_pr, pr_str)
                if pr_data.get("state") == "closed":
                    print(f"PR #{pr_str} already closed; skipped")
                    break

                sha = pr_data.get("head", {}).get("sha", "")
                mergeable = pr_data.get("mergeable") is True
                ci_state = reads.read(_get_commit_status, sha) if sha else ""
            except GiteaTransientError as exc:
                retries += 1
                print(f"transient: {exc}; retrying")
                mergeable, ci_state, sha = False, "", ""

            if mergeable and ci_state == "success":
                rc = _attempt_merge(base_url, reads.token, repo, pr_str, sha)
                if rc != 0:
                    _note_retries(retries)
                    return rc
                break

            now = time.monotonic()
            if now >= end_time:
                print(f"DEADLINE waiting for PR #{pr_str}")
                _note_retries(retries)
                return 1

            sleep_for = min(args.interval, max(0.0, end_time - now))
            if sleep_for > 0:
                time.sleep(sleep_for)
    _note_retries(retries)
    return 0


def cmd_wait_ci(args: argparse.Namespace, base_url: str, repo: str, token: str) -> int:
    """Poll commit status until non-pending and non-empty or deadline; reads with no answer are retried."""
    reads = _WaitingReads(base_url, repo, token)
    end_time = time.monotonic() + args.deadline
    retries = 0
    while True:
        try:
            ci_state = reads.read(_get_commit_status, args.sha)
        except GiteaTransientError as exc:
            retries += 1
            print(f"transient: {exc}; retrying")
            ci_state = ""
        if ci_state not in ("", "pending"):
            print(ci_state)
            _note_retries(retries)
            return 0

        now = time.monotonic()
        if now >= end_time:
            print("DEADLINE")
            _note_retries(retries)
            return 1

        sleep_for = min(args.interval, max(0.0, end_time - now))
        if sleep_for > 0:
            time.sleep(sleep_for)


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser."""
    parser = argparse.ArgumentParser(description="Gitea PR helper CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_open = sub.add_parser("open", help="Open a pull request")
    p_open.add_argument("--head", required=True, help="Head branch")
    p_open.add_argument("--base", default="main", help="Base branch (default: main)")
    p_open.add_argument("--title", required=True, help="Pull request title")
    body_group = p_open.add_mutually_exclusive_group(required=True)
    body_group.add_argument("--body-file", help="Path to file containing PR body")
    body_group.add_argument("--body", help="PR body text")
    p_open.add_argument("--repo", help="Repository owner/name")

    p_merge = sub.add_parser("merge", help="Merge a pull request")
    p_merge.add_argument("pr", help="Pull request number")
    p_merge.add_argument("--repo", help="Repository owner/name")

    p_mwr = sub.add_parser("merge-when-ready", help="Poll and merge PRs in order")
    p_mwr.add_argument("prs", nargs="+", help="Pull request numbers")
    p_mwr.add_argument("--repo", help="Repository owner/name")
    p_mwr.add_argument("--interval", type=float, default=30.0, help="Poll interval in seconds")
    p_mwr.add_argument("--deadline", type=float, default=3600.0, help="Deadline in seconds")

    p_wait = sub.add_parser("wait-ci", help="Wait for commit CI status")
    p_wait.add_argument("sha", help="Commit SHA")
    p_wait.add_argument("--repo", help="Repository owner/name")
    p_wait.add_argument("--deadline", type=float, default=2400.0, help="Deadline in seconds")
    p_wait.add_argument("--interval", type=float, default=30.0, help="Poll interval in seconds")

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        base_url, repo = resolve_base_and_repo(getattr(args, "repo", None))
        token = resolve_token(base_url)
        if args.command == "open":
            return cmd_open(args, base_url, repo, token)
        if args.command == "merge":
            return cmd_merge(args, base_url, repo, token)
        if args.command == "merge-when-ready":
            return cmd_merge_when_ready(args, base_url, repo, token)
        if args.command == "wait-ci":
            return cmd_wait_ci(args, base_url, repo, token)
        return 1
    except GiteaAPIError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ValueError:
        # A 2xx reply whose body isn't JSON (a proxy page, say). Name nothing but the fact.
        print("Gitea sent a reply that isn't JSON", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
