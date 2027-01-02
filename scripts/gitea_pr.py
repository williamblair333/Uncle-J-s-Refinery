#!/usr/bin/env python3
"""Standard-library CLI for Gitea pull request workflows.

Runbook gate. New recipes, entry points, schedules, and feature installers
require a Runbook section in the top-level README, a docs page, or a changed
nested README. The section must name each new entry point by its repo-relative
path and each new recipe or module as `just <name>`.
Module recipes can also be named as `just <module>::<recipe>` or
`just <module> <recipe>`.
The section must also name scheduled commands. Schedules without an
identifiable command require a changed doc.
Document Get inputs, Install, Configure, Verify, and Undo, with a configuration
knob or an explanation in Configure when there are no settings. Set
GITEA_PR_NO_RUNBOOK to a reason to override the gate and record it in the PR.
Use --no-ci only when the PR base and head have no workflows and the head has no statuses.
The repository must be listed in config/gitea-no-ci-repos.txt as committed on origin/main (never the
working tree, so an unmerged worktree edit can't widen it). Adding a repository is a one-line Refinery PR.
Known limit: a CI status that lands between the last status read and the merge POST
can't be caught client-side; Gitea's merge endpoint has no atomic zero-status check.
"""

from __future__ import annotations

import argparse
import io
import http.client
import json
import os
import re
import shlex
import subprocess
import sys
import time
import tokenize
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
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
    # Hooks that live outside hooks/ (the Refinery's). On 2027-01-01, 19 of its 55 hook files were missing here, so
    # a change to them merged without a clean install. tests/test_gitea_pr.py fails when a registered one is missing.
    "features/*/*.py",
    "scripts/context_pct/*.py",
    "scripts/memweave/*",
    "scripts/qfwatch/precompact.py",
    "scripts/commit-doc-guard.sh",
    "scripts/post-merge-hook.sh",
    "scripts/qf_finish_check.py",
    "scripts/review-check.sh",
    "scripts/session-end-check.sh",
    "scripts/session-notify.sh",
    "scripts/session-start-autofix.sh",
    "scripts/skill-link.sh",
    "scripts/skill-suggest.sh",
)


_SEEN_TOKENS: set[str] = set()


def _redact(text: str) -> str:
    if not _SEEN_TOKENS:
        return text
    pattern = "|".join(re.escape(token) for token in sorted(_SEEN_TOKENS, key=len, reverse=True))
    return re.sub(pattern, "[redacted]", text)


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
        _SEEN_TOKENS.add(token)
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
                    _SEEN_TOKENS.add(val)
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


def _get_combined_status(base_url: str, token: str, repo: str, sha: str) -> dict[str, Any]:
    _, data, _ = api_request(base_url, token, "GET", f"/api/v1/repos/{repo}/commits/{sha}/status")
    return data if isinstance(data, dict) else {}


NO_CI_REPORTED = "no CI reported"


def _get_commit_status(base_url: str, token: str, repo: str, sha: str) -> str:
    """Combined commit status state, or NO_CI_REPORTED: Gitea says "pending" for a commit with no statuses."""
    return _ci_state(_get_combined_status(base_url, token, repo, sha))


def _ci_state(combined: dict[str, Any]) -> str:
    state = str(combined.get("state") or "")
    return NO_CI_REPORTED if state in ("", "pending") and not combined.get("statuses") else state


FAILED_CI_STATES = ("failure", "error", "warning")


def _failed_contexts(reads: _WaitingReads, sha: str, statuses: Any) -> list[str]:
    """Prefer the combined snapshot, falling back to newest-first commit history."""
    if not statuses:
        path = f"/api/v1/repos/{reads.repo}/commits/{sha}/statuses"
        try:
            _, statuses, _ = api_request(reads.base_url, reads.token, "GET", path)
        except (GiteaAPIError, ValueError, OSError, http.client.HTTPException):
            return []
    if not isinstance(statuses, list):
        return []
    latest = {}
    for entry in statuses:
        context = entry.get("context") if isinstance(entry, dict) else None
        if isinstance(context, str) and context:
            latest.setdefault(context, entry.get("status") or entry.get("state"))
    return [name for name, state in latest.items() if state in FAILED_CI_STATES]


MERGE_MARKER = "Merged-by: gitea_pr.py"


def _attempt_merge(
    reads: _WaitingReads, pr: str, sha: str, recheck: Callable[[], bool] | None = None
) -> int:
    """POST merge for a PR pinned to sha; verify real merge on non-200."""
    retries = 0
    try:
        while True:
            try:
                code, data, raw = api_request(
                    reads.base_url,
                    reads.token,
                    "POST",
                    f"/api/v1/repos/{reads.repo}/pulls/{pr}/merge",
                    payload={
                        "Do": "merge",
                        "head_commit_id": sha,
                        "MergeMessageField": MERGE_MARKER,
                    },
                    allow_error_status=True,
                )
            except GiteaTransientError as exc:
                # The POST may have gone through. Re-read before deciding.
                print(f"merge request got no answer ({exc}); re-reading PR #{pr}")
                return _merged_after_lost_reply(reads, pr)
            if code == 200:
                print(f"merged PR #{pr}")
                return 0
            if code in (401, 403):
                print(f"merge failed: HTTP {code}")
                return 1

            message = data.get("message") if isinstance(data, dict) else None
            busy = code == 405 and isinstance(message, str) and "try again later" in message.casefold()
            if not busy:
                print(f"merge failed: HTTP {code} {_redact(raw)}".strip())

            pr_after = reads.read(_get_pr, pr)
            if pr_after.get("merged") is True and (busy or pr_after.get("state") == "closed"):
                print(f"merge landed despite Gitea's busy reply for PR #{pr}" if busy else "already merged")
                return 0
            if not busy:
                return 1
            if pr_after.get("state") != "open":
                print(f"STOP: PR #{pr} closed without merging after Gitea's busy reply")
                return 1
            # q90: Gitea gives the same "try again later" 405 for a conflicted PR. Retrying can't fix that,
            # and "busy" sends the reader the wrong way (#732, a RUNBOOKS conflict, read as busy 3 times).
            if pr_after.get("mergeable") is False:
                print(f"STOP: conflict: PR #{pr} can't merge (mergeable=false); rebase onto origin/main")
                return 1
            if (pr_after.get("head") or {}).get("sha") != sha:
                print(f"STOP: PR #{pr} head changed after Gitea's busy reply")
                return 1
            if retries == 3:
                print("STOP: Gitea still busy after 3 retries")
                return 1
            time.sleep(float(os.environ.get("GITEA_BUSY_PAUSE") or 15))
            if recheck is not None and not recheck():
                return 1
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


def _check_clean_machine_gate(base: str, head: str = "HEAD") -> tuple[bool, str]:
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
        ["git", "rev-parse", head],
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
        ["git", "diff", "--name-only", "--no-renames", f"{base}...{head_sha}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if diff_proc.returncode != 0:
        detail = diff_proc.stderr.strip() or f"exit {diff_proc.returncode}"
        print(f"refusing: git diff against {base}...HEAD failed ({detail})")
        return False, ""

    changed = [line.strip() for line in diff_proc.stdout.splitlines() if line.strip()]
    matching = [
        path for path in changed
        if any(_match_gate_pattern(path, pat) for pat in GATE_PATH_PATTERNS)
    ]
    if not matching:
        return True, ""

    # A repo with its own installer test needs a pass of that one; the first-run gate checks far less.
    # The base is asked too, so a branch that removes the test isn't sent to the easier gate.
    in_base = subprocess.run(["git", "cat-file", "-e", f"{base}:scripts/clean-install-gate.sh"],
                             cwd=repo_root, capture_output=True, check=False).returncode == 0
    if in_base or (Path(repo_root) / "scripts" / "clean-install-gate.sh").is_file():
        report_path = Path(repo_root) / "state" / "clean-install-gate.json"
        command = "bash scripts/clean-install-gate.sh"
    else:
        report_path = Path(repo_root) / ".first-run-gate" / "report.json"
        command = "python3 features/product-quality/first_run_gate.py ."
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
        f"Run: {command}, then open again."
    )
    return False, ""


RUNBOOK_STEPS = ("Get inputs", "Install", "Configure", "Verify", "Undo")
RUNBOOK_RECIPE = re.compile(
    r"""^@?([A-Za-z_][\w-]*)(?:[ \t]+(?:[^:\s"'\x60]|"[^"]*"|'[^']*'|`[^`]*`)+)*[ \t]*:(?!=)"""
)
RUNBOOK_MODULE = re.compile(r"^mod[ \t]+([A-Za-z_][\w-]*)(?:[ \t]|$)")
PYTHON_MAIN_GUARD = re.compile(r"""^if[ \t]+__name__[ \t]*==[ \t]*(['"])__main__\1[ \t]*:""", re.M)


# A field can contain wildcards, values, ranges, lists, and step intervals.
def _cron_field(value: str) -> str:
    item = rf"(?:\*|{value}(?:-{value})?)(?:/[1-9]\d*)?"
    return rf"{item}(?:,{item})*"


CRON_FIELDS = (
    _cron_field(r"[0-5]?\d"),
    _cron_field(r"(?:[01]?\d|2[0-3])"),
    _cron_field(r"(?:0?[1-9]|[12]\d|3[01])"),
    _cron_field(r"(?:0?[1-9]|1[0-2]|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"),
    _cron_field(r"(?:0?[0-7]|Sun|Mon|Tue|Wed|Thu|Fri|Sat)"),
)
CRON_EXPRESSION = r"[ \t]+".join(CRON_FIELDS)
RUNBOOK_SCHEDULE_MARKER = re.compile(
    r"(?<![\w-])--install-cron(?![\w-])",
    re.IGNORECASE,
)
# q73: a crontab COMMAND (it installs or edits a schedule), not the bare word: a
# `crontab*)` case pattern, a 'crontab.bak' name or prose ("edit the crontab") is no
# schedule. Command position = line start or after shell/quote/list punctuation,
# optionally behind wrappers (sudo, env, command, nohup, nice, timeout, xargs, stdbuf,
# exec) and a path (/usr/bin/crontab); then end of line, a closing quote/bracket/separator, an argument, or a
# call (a Python `crontab("-", table)` wrapper). `crontab -l` alone only reads.
# A command wrapper and its options: `sudo -u x`, `env -i A=b`, `nice -n 5`, `timeout 5s`.
CRONTAB_WRAPPER = (
    r"(?:(?:sudo|env|command(?!\s+-[vV]\b)|exec|nohup|nice|timeout|xargs|stdbuf)"
    r"(?:\s+(?:-\w(?:\s+[\w.@-]+)?|--?[\w-]+(?:=\S*)?|\w+=\S*|\d+[smhd]?))*\s+)"
)
RUNBOOK_CRONTAB = re.compile(
    r"""(?:(?:^\s*|[;&|(`'"=\[,{:]\s*)(?:""" + CRONTAB_WRAPPER + r""")*|\b(?:""" + CRONTAB_WRAPPER + r""")+)
        (?:(?:/[\w.-]+)*/)?crontab
        (?!\s+-l\b|\(\s*['"]-l['"]\s*\)|['"]\s*,\s*['"]-l['"])
        (?=\s*$|\s*['"`)\],;|&]|\s+[^\s#*?)]|\()""",
    re.IGNORECASE | re.VERBOSE | re.MULTILINE,
)
PRINTF_RESIDUE = re.compile(r"(?:(?:[ \t]+%[-+ #0-9.]*[sqdi])+(?:\\n)?|\\n)['\"]?[ \t]*\\?[ \t]*$")
RUNBOOK_CRON_LABEL = re.compile(r"(?<=\S)[ \t]+#[ \t]+uncle-j-[\w-]+[ \t]*$")
RUNBOOK_CRON = re.compile(
    rf"(?<![\w*/,.@-])(?:{CRON_EXPRESSION}|"
    r"@(?:reboot|yearly|annually|monthly|weekly|daily|midnight|hourly))(?=$|[ \t\"'])",
    re.IGNORECASE,
)
CRON_SETTING = re.compile(r"^\s*(?:job|cron|schedule)\s*[:=]", re.IGNORECASE)
CRON_PATH = r"(?:[\w.$~{}-]*/)+[\w.$~{}-]+"
CRON_PROGRAM = re.compile(rf"{CRON_PATH}|[\w.-]+")
CRON_RUNNER = r"(?:(?:[\w.-]*/)*(?:bash|sh|python(?:3(?:\.\d+)?)?))"
MARKDOWN_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?\s*$")
MARKDOWN_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
MARKDOWN_BLOCK = re.compile(r"^ {0,3}(?:>|[-*+](?=\s|$)|\d{1,9}[.)](?=\s|$)|([-*_])(?:[ \t]*\1){2,}[ \t]*$)")
RUNBOOK_LABEL = re.compile(
    r"^\s*(?:[-*+]\s+)?\*\*(Get inputs|Install|Configure|Verify|Undo):?\*\*"
    r"(?:[ \t]*:[ \t]*|[ \t]+|$)(.*)$", re.IGNORECASE,
)
RUNBOOK_KNOB = re.compile(r"`(?:-{1,2}[A-Za-z0-9][\w-]*|\$?[A-Za-z_][\w.-]*|(?:[\w.-]*/)+[\w.-]+)(?:=[^`\s]+)?`")


# Commands a cron line runs another command through: name -> (flags taking a value,
# positional arguments before the command). flock -c takes its command as a string.
CRON_WRAPPERS = {
    "env": ({"-u", "--unset", "-C", "--chdir"}, 0),
    "timeout": ({"-s", "--signal", "-k", "--kill-after"}, 1),
    "nice": ({"-n", "--adjustment"}, 0),
    "ionice": ({"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"}, 0),
    "flock": ({"-w", "--wait", "--timeout", "-E", "--conflict-exit-code"}, 1),
    "nohup": (set(), 0),
    "setsid": (set(), 0),
    "chronic": (set(), 0),
    "stdbuf": ({"-i", "-o", "-e"}, 0),
    "sudo": ({"-u", "--user", "-g", "--group", "-C"}, 0),
    "uv": ({"--with", "--python", "-p", "--project", "--directory", "--package",
            "--extra", "--group", "--env-file"}, 0),
}
CRON_SEPARATORS = {"&&", "||", ";", "|", "&"}
CRON_COMMAND = re.compile(
    rf"(?:{CRON_PATH}|{CRON_RUNNER}|cd|just|{'|'.join(map(re.escape, CRON_WRAPPERS))})(?=$|[\s\"'])"
    r"|[A-Za-z_][\w]*="
)
CRON_INVOCATION = re.compile(r"(?:[\w.-]*/)*just[ \t]+(?P<recipe>[\w-]+(?:::[\w-]+)*)")
CRON_SHELL_SYNTAX = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`|\\.|(?<!\S)\#.*|&>>?|[<>]+&?|&&|\|\||[;|&()]"""
)
INLINE_CODE = re.compile(r"`+|<!--")


def _cron_words(words: list[str]) -> tuple[list[str], str | None]:
    """Drop leading assignments and wrapper commands; return (words, flock -c string)."""
    i = 0
    while i < len(words):
        word = words[i]
        if re.fullmatch(r"[A-Za-z_]\w*=.*", word):
            i += 1
            continue
        name = word.rsplit("/", 1)[-1]
        if word.startswith(("$", "~")) or name not in CRON_WRAPPERS:
            break
        takes_value, positional = CRON_WRAPPERS[name]
        i += 1
        if name == "uv":
            if i >= len(words) or words[i] != "run":
                return words[i - 1:], None
            i += 1
        while i < len(words) and words[i].startswith("-") and words[i] != "-":
            flag = words[i]
            i += 1
            if name == "flock" and flag in {"-c", "--command"}:
                return [], words[i] if i < len(words) else None
            if flag in takes_value:
                i += 1
        if name == "flock" and i + 1 < len(words) and words[i + 1] in {"-c", "--command"}:
            return [], words[i + 2] if i + 2 < len(words) else None
        i += positional
    return words[i:], None


def _cron_segments(command: str) -> Iterator[str]:
    """Split at shell operators while retaining the original command text."""
    start = 0
    end = len(command)
    parentheses = 0
    for match in CRON_SHELL_SYNTAX.finditer(command):
        token = match[0]
        if token == "(":
            parentheses += 1
        elif token == ")" and parentheses:
            parentheses -= 1
        elif token.startswith("#"):
            end = match.start()
            break
        elif not parentheses and token in CRON_SEPARATORS:
            yield command[start:match.start()].strip()
            start = match.end()
    yield command[start:end].strip()


def _cron_command_names(command: str, depth: int = 0) -> set[str]:
    """Return one required name per command, looking through known wrappers."""
    names: set[str] = set()
    for segment in _cron_segments(command):
        if not segment:
            continue
        lexer = shlex.shlex(segment, posix=True, punctuation_chars="<>")
        lexer.whitespace_split = True
        lexer.commenters = ""
        try:
            words, inner = _cron_words(list(lexer))
        except ValueError:
            names.add(segment)
            continue
        if inner and depth < 3:
            names.update(_cron_command_names(inner, depth + 1))
            continue
        if len(words) > 1 and words[0] == "cd" and not words[1].startswith(("<", ">")):
            continue
        if len(words) > 1 and (invocation := CRON_INVOCATION.fullmatch(" ".join(words[:2]))):
            names.add(f"just {invocation['recipe']}")
            continue
        if words and re.fullmatch(CRON_RUNNER, words[0]):
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[1:]
        path = words[0] if words else ""
        names.add(path.removeprefix("./") if CRON_PROGRAM.fullmatch(path) else segment)
    return names


def _runbook_git(*args: str, failure: str = "could not read git data") -> str:
    proc = subprocess.run(
        ["git", *args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = proc.stderr.decode(errors="replace").strip()
        raise GiteaAPIError(f"{failure} ({detail})")
    return proc.stdout.decode(errors="surrogateescape")


def _just_entries(content: str) -> set[tuple[str, str]]:
    entries = set()
    for line in content.splitlines():
        module = RUNBOOK_MODULE.match(line)
        recipe = RUNBOOK_RECIPE.match(line)
        if module:
            entries.add(("module", module[1]))
        elif recipe and recipe[1] not in {"set", "import", "mod", "alias"}:
            entries.add(("recipe", recipe[1]))
    return entries


def _has_python_main_guard(content: str) -> bool:
    if not PYTHON_MAIN_GUARD.search(content):
        return False
    # A guard-shaped line inside a multiline string is a string token.
    try:
        for token in tokenize.generate_tokens(io.StringIO(content).readline):
            if token.type == tokenize.NAME and token.string == "if" and token.start[1] == 0:
                if PYTHON_MAIN_GUARD.match(token.line):
                    return True
    except (tokenize.TokenError, SyntaxError):
        pass
    return False


def _unit_values(content: str, directive: str) -> set[str]:
    values = set()
    for line in content.splitlines():
        key, equals, value = line.partition("=")
        if equals and key.strip() == directive:
            values.add(value.strip())
    return values


def _runbook_triggers(
    base: str, head: str, changed: dict[str, str], renamed: dict[str, str],
) -> tuple[list[tuple[str, str]], set[str], dict[str, set[str]]]:
    triggers: list[tuple[str, str]] = []
    names: set[str] = set()
    schedules: dict[str, set[str]] = {}
    revision = f"{base}...{head}"
    merge_base = _runbook_git("merge-base", base, head).strip()
    for path, status in changed.items():
        parts = path.split("/")
        filename = parts[-1]
        if (
            {"tests", "test", "docs"}.intersection(parts[:-1])
            or filename.endswith((".md", ".rst"))
            or re.match(r"test_|.*_test\.", filename)
        ):
            continue

        if path == "justfile":
            old = set()
            if status in {"M", "T"}:
                old = _just_entries(_runbook_git("show", f"{merge_base}:{path}"))
            new = _just_entries(_runbook_git("show", f"{head}:{path}"))
            for kind, name in sorted(new - old):
                triggers.append((path, f"{kind} {name}"))
                names.add(f"just {name}::" if kind == "module" else f"just {name}")

        # A path-limited diff would treat a renamed file as entirely new.
        diff_target = (
            (f"{merge_base}:{renamed[path]}", f"{head}:{path}")
            if path in renamed
            else (revision, "--", f":(top,literal){path}")
        )
        patch = _runbook_git(
            "diff", "--no-ext-diff", "--no-textconv", "--no-relative",
            "--unified=0", *diff_target,
        )
        in_hunk = False
        schedule_names: set[str] = set()
        has_schedule = False
        mentions_crontab = False
        service = path.endswith(".service")
        timer = path.endswith(".timer")
        drop_in_dir = parts[-2] if len(parts) > 1 and filename.endswith(".conf") else ""
        directive = ""
        if service or drop_in_dir.endswith(".service.d"):
            directive = "ExecStart"
        elif timer or drop_in_dir.endswith(".timer.d"):
            directive = "OnCalendar"
        if directive:
            old_path = renamed.get(path, path)
            old = "" if status == "A" else _runbook_git("show", f"{merge_base}:{old_path}")
            new = _runbook_git("show", f"{head}:{path}")
            new_values = _unit_values(new, directive) - _unit_values(old, directive)
            if new_values:
                has_schedule = True
                if directive == "ExecStart":
                    for value in new_values:
                        schedule_names |= _cron_command_names(value.lstrip("@-:+!|"))
                else:
                    schedule_names.add(path if timer else drop_in_dir.removesuffix(".d"))

        lower_filename = filename.lower()
        skip_cron_line = (
            lower_filename.startswith(("changelog", "handoff"))
            or lower_filename.endswith(".txt")
            or any(part.lower() in {"changelog.d", "handoff.d"} for part in parts[:-1])
        )
        crontab = filename in {"cron", "crontab"} or filename.endswith(".cron") or "cron.d" in parts
        for line in patch.split("\n"):
            if line.startswith("@@ "):
                in_hunk = True
            if not in_hunk or not line.startswith("+"):
                continue
            addition = line[1:].rstrip("\r")
            unit_key, equals, _ = addition.partition("=")
            if directive and equals and unit_key.strip() == directive:
                continue
            marker = RUNBOOK_SCHEDULE_MARKER.search(addition)
            cron = None if skip_cron_line else RUNBOOK_CRON.search(addition)
            mentions_crontab |= bool(RUNBOOK_CRONTAB.search(addition))
            if marker:
                has_schedule = True
            if cron:
                command = addition[cron.end():].strip()
                prefix = addition[:cron.start()].rstrip()
                if prefix.endswith(("\"", "'")):
                    command = command.removesuffix(prefix[-1]).rstrip()
                # q89: a cron line built with printf ends in format residue (`… 2>&1 %s\n' \`): drop the
                # trailing specifiers, the `\n`, the closing quote and a line continuation, so the schedule
                # command is what cron runs and a runbook can name it.
                command = PRINTF_RESIDUE.sub("", command)
                # A standalone cron line can use a bare command. Embedded
                # expressions still need context to distinguish them from prose.
                if (
                    crontab or marker or CRON_SETTING.match(addition)
                    or CRON_COMMAND.match(command.lstrip("\"'")) or RUNBOOK_CRON_LABEL.search(command)
                    or (not prefix and command and not re.fullmatch(r"[\d \t]+|#.*", command))
                ):
                    has_schedule = True
                    schedule_names |= _cron_command_names(command)

        if mentions_crontab and not has_schedule:
            old_path = renamed.get(path, path)
            old = "" if status == "A" else _runbook_git("show", f"{merge_base}:{old_path}")
            has_schedule = not RUNBOOK_CRONTAB.search(old)

        new_destination = status.startswith(("A", "R", "C"))
        if has_schedule or (new_destination and (service or timer)):
            triggers.append((path, "schedule"))
            schedules[path] = schedule_names
        if new_destination and re.fullmatch(r"features/[^/]+/install\.sh", path):
            triggers.append((path, "feature installer"))
            names.add(path)
        if new_destination and re.fullmatch(r"hooks/.+\.sh", path):
            triggers.append((path, "hook entry point"))
            names.add(path)
        elif re.match(r"(?:scripts/|bin/|features/[^/]+/)", path):
            content = _runbook_git("show", f"{head}:{path}")
            shebang = content.startswith("#!")
            main_guard = _has_python_main_guard(content)
            if not (shebang or main_guard):
                continue
            old = "" if new_destination else _runbook_git("show", f"{merge_base}:{path}")
            if (shebang and not old.startswith("#!")) or (main_guard and not _has_python_main_guard(old)):
                triggers.append((path, "executable entry point"))
                names.add(path)
    return triggers, names, schedules


def _markdown_boundary(line: str) -> bool:
    return not line.strip() or bool(MARKDOWN_HEADING.match(line) or SETEXT_UNDERLINE.match(line))


def _markdown_fence(line: str) -> re.Match[str] | None:
    marker = MARKDOWN_FENCE.match(line)
    if marker and not (marker[1][0] == "`" and "`" in marker[2]):
        return marker
    return None


def _markdown_closes_inline_code(lines: list[str], index: int, line: str, opener: re.Match[str]) -> bool:
    ticks = opener[0]
    if any(token[0] == ticks for token in INLINE_CODE.finditer(line, opener.end())):
        return True
    if _markdown_boundary(lines[index]):
        return False
    for following in range(index + 1, len(lines)):
        line = lines[following]
        if _markdown_boundary(line) or _markdown_fence(line):
            break
        if any(token[0] == ticks for token in INLINE_CODE.finditer(line)):
            return True
    return False


def _markdown_lines(markdown: str) -> Iterator[tuple[str, bool, bool]]:
    """Yield lines with fence delimiter and fenced content flags."""
    fence = ""
    in_comment = False
    inline_ticks = 0
    lines = markdown.splitlines()
    for index, line in enumerate(lines):
        if fence:
            marker = MARKDOWN_FENCE.match(line)
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            yield line, not fence, bool(fence)
            continue
        marker = _markdown_fence(line) if not in_comment else None
        if marker:
            inline_ticks = 0
            fence = marker[1]
            yield line, True, False
            continue

        paragraph_boundary = _markdown_boundary(line)
        if paragraph_boundary:
            inline_ticks = 0
        clean = ""
        while line:
            if in_comment:
                _, end, line = line.partition("-->")
                in_comment = not end
            else:
                for token in INLINE_CODE.finditer(line):
                    if token[0] == "<!--":
                        if not inline_ticks:
                            clean += line[:token.start()]
                            line = line[token.end():]
                            in_comment = True
                            break
                    elif inline_ticks == len(token[0]):
                        inline_ticks = 0
                    elif not inline_ticks and _markdown_closes_inline_code(lines, index, line, token):
                        inline_ticks = len(token[0])
                else:
                    clean += line
                    line = ""
        if paragraph_boundary:
            inline_ticks = 0
        yield clean, False, False


def _runbook_sections(markdown: str) -> Iterator[tuple[str, dict[str, str]]]:
    """Yield each Runbook section's text and parsed steps."""
    level = 0
    step = ""
    steps: dict[str, str] = {}
    section_lines: list[str] = []
    lines = list(_markdown_lines(markdown))
    skip_underline = False
    for (line, delimiter, fenced), (following, _, _) in zip(lines, lines[1:] + [("", False, False)]):
        if skip_underline:
            skip_underline = False
            continue
        if delimiter or fenced:
            if level:
                section_lines.append(line)
            if fenced and step:
                steps[step] += line + "\n"
            continue

        heading = MARKDOWN_HEADING.match(line)
        title = ""
        depth = 0
        if heading:
            title = re.sub(r"(?:^|[ \t]+)#+$", "", heading[2] or "").strip().lower()
            depth = len(heading[1])
        elif (
            line.strip() and not line.startswith(("    ", "\t"))
            and not MARKDOWN_BLOCK.match(line) and not RUNBOOK_LABEL.match(line)
        ):
            underline = SETEXT_UNDERLINE.match(following)
            if underline:
                title = line.strip().lower()
                depth = 1 if underline[1][0] == "=" else 2
                skip_underline = True
        runbook = depth in (2, 3) and title == "runbook"
        if level and (runbook or 0 < depth <= level):
            yield "\n".join(section_lines), steps
            level, step, steps, section_lines = 0, "", {}, []
        if runbook:
            level = depth
            continue
        if not level:
            continue
        section_lines.append(line)
        if depth:
            step = ""
        label = RUNBOOK_LABEL.match(line)
        if label:
            step = label[1].lower()
            steps.setdefault(step, "")
            steps[step] += label[2] + "\n"
        elif depth and title in {name.lower() for name in RUNBOOK_STEPS}:
            step = title
            steps.setdefault(step, "")
        elif step and not depth:
            steps[step] += line + "\n"
    if level:
        yield "\n".join(section_lines), steps


def _has_runbook_words(content: str) -> bool:
    content = re.sub(r"\bn\s*/\s*a\b|\bnot applicable\b", "", content, flags=re.I)
    return any(word.casefold() not in {"tbd", "todo", "na", "placeholder"}
               for word in re.findall(r"[^\W\d_]+", content))


def _runbook_problems(steps: dict[str, str]) -> list[str]:
    problems = []
    for name in RUNBOOK_STEPS:
        key = name.lower()
        content = steps.get(key, "").strip()
        if key not in steps:
            problems.append(f"missing {name}")
        elif not _has_runbook_words(content):
            problems.append(f"empty {name}")
        elif name == "Configure" and not (
            RUNBOOK_KNOB.search(content)
            or (
                (reason := re.search(r"\bno settings\b[^.!?\n]*?(?::|\bbecause\b)\s*(.+)",
                                     content, re.IGNORECASE))
                and _has_runbook_words(reason[1])
            )
        ):
            problems.append("Configure needs a backticked settings knob or a reason for no settings")
    return problems


def _open_body(args: argparse.Namespace) -> str:
    if args.body_file is not None:
        return Path(args.body_file).read_text(encoding="utf-8")
    return args.body


def _names_commands(text: str, names: set[str]) -> bool:
    for name in names:
        pattern = re.escape(name)
        if name.startswith("just "):
            target = name.removeprefix("just ")
            if target.endswith("::"):
                pattern = r"just[ \t]+" + re.escape(target[:-2]) + r"(?:(?:::|[ \t]+)[\w-]+)?"
            else:
                pattern = r"just[ \t]+" + re.escape(target)
        elif not name.startswith("/"):
            pattern = r"(?:\./)?" + pattern
        if not re.search(rf"(?<![\w./-]){pattern}(?![\w/-]|\.[\w.]|::)", text):
            return False
    return True


def _check_runbook_gate(args: argparse.Namespace, base: str, head: str) -> tuple[bool, str]:
    """Return (allowed, body_suffix) for the proposed head branch."""
    revision = f"{base}...{head}"
    entries = _runbook_git(
        "diff", "--no-relative", "--find-copies", "--name-status", "-z",
        "--diff-filter=ACMRT", revision,
    )
    changed: dict[str, str] = {}
    renamed: dict[str, str] = {}
    fields = iter(entries.split("\0")[:-1])
    for status in fields:
        path = next(fields)
        if status.startswith(("C", "R")):
            source, path = path, next(fields)
            renamed[path] = source
        changed[path] = status
    triggers, names, schedules = _runbook_triggers(base, head, changed, renamed)
    if not triggers:
        return True, ""

    problems = _runbook_problems({})
    problem_doc = ""
    for path in _runbook_git("ls-tree", "-r", "--name-only", "--full-tree", "-z", head).split("\0"):
        general_doc = path == "README.md" or (
            path.startswith("docs/") and path.endswith(".md")
        )
        touched_doc = path in changed and (general_doc or path.endswith("/README.md"))
        if not (general_doc or touched_doc):
            continue
        markdown = _runbook_git("show", f"{head}:{path}")
        for section_text, section in _runbook_sections(markdown):
            if not _names_commands(section_text, names) or any(
                (not commands and not touched_doc) or not _names_commands(section_text, commands)
                for commands in schedules.values()
            ):
                continue
            issues = _runbook_problems(section)
            if not issues:
                return True, ""
            if len(issues) < len(problems) or not problem_doc:
                problems, problem_doc = issues, path

    reason = os.environ.get("GITEA_PR_NO_RUNBOOK", "").strip()
    if reason:
        return True, f"\n\n> Runbook gate overridden: {reason}"

    triggered = ", ".join(f"{path} ({kind})" for path, kind in dict.fromkeys(triggers))
    location = f" in {problem_doc}" if problem_doc else ""
    print(f"refusing: runbook gate triggered by {triggered}. Runbook{location}: {', '.join(problems)}.")
    try:
        body_only = any(not _runbook_problems(section) for _, section in _runbook_sections(_open_body(args)))
    except (OSError, UnicodeError):
        body_only = False
    if body_only:
        print("The runbook must live in a repo doc (README.md or docs/), because the PR body leaves the repo on merge.")
    else:
        print("Add or update a Runbook in README.md or docs/ and commit it to the branch.")
    return False, ""


def _fetch_branch(branch: str, remote: str = "origin", *, allow_cached: bool = True) -> str:
    remote_ref = f"refs/remotes/{remote}/{branch}"
    fetch_options = [] if allow_cached else ["--refmap="]
    try:
        _runbook_git(
            "fetch", *fetch_options, remote, f"+refs/heads/{branch}:{remote_ref}",
            failure=f"could not fetch {remote} {branch}",
        )
    except GiteaAPIError as exc:
        if not allow_cached:
            raise
        if not _local_commit(remote_ref):
            raise GiteaAPIError(f"{exc}. No local {remote_ref}") from exc
        print(f"warning: {exc}. Using local {remote_ref}", file=sys.stderr)
    return remote_ref


def _local_commit(ref: str) -> str:
    try:
        return _runbook_git("rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    except GiteaAPIError:
        return ""


def cmd_open(args: argparse.Namespace, base_url: str, repo: str, token: str) -> int:
    """Open a pull request after checking both gates, compare commits, and duplicates."""
    body_suffix = runbook_suffix = ""
    head_owner, separator, branch = args.head.partition(":")
    fork = bool(separator)
    if fork and (not head_owner or not branch):
        raise GiteaAPIError("cross-repo head must use owner:branch")
    if not fork:
        branch = args.head
    base_remote = "upstream" if fork else "origin"
    try:
        base = _fetch_branch(args.base, base_remote, allow_cached=not fork)
    except GiteaAPIError as exc:
        reason = os.environ.get("GITEA_PR_NO_RUNBOOK", "").strip()
        if fork or not reason:
            raise GiteaAPIError(f"refusing: {exc}") from exc
        base = f"refs/heads/{args.base}"
        print(f"warning: {exc}. Proceeding with GITEA_PR_NO_RUNBOOK", file=sys.stderr)
        runbook_suffix = f"\n\n> Runbook gate overridden: {reason}"

    if fork:
        head = _fetch_branch(branch, allow_cached=False)
    else:
        local = _local_commit(f"refs/heads/{branch}")
        try:
            head = _local_commit(_fetch_branch(branch))
        except GiteaAPIError:
            if not local:
                raise
            head = local
        if not head:
            raise GiteaAPIError(f"could not resolve origin/{branch}")
        if local and local != head:
            raise GiteaAPIError(f"refusing: {branch} differs from origin/{branch}. Please push first.")
    if runbook_suffix and not _local_commit(base):
        # No base to diff against: the clean-machine gate can't run, so only its own override passes.
        if os.environ.get("GITEA_PR_GATE_OVERRIDE", "") != "1":
            print(
                f"refusing: no local {base} or refs/remotes/origin/{args.base} to run the clean-machine gate "
                f"against. Fetch origin {args.base}, or set GITEA_PR_GATE_OVERRIDE=1."
            )
            return 1
        body_suffix = (
            "\n\n> Opened with GITEA_PR_GATE_OVERRIDE=1: no local base, clean-machine gate not run."
        )
    else:
        allowed, body_suffix = _check_clean_machine_gate(base, head)
        if not allowed:
            return 1
    if not runbook_suffix:
        allowed, runbook_suffix = _check_runbook_gate(args, base, head)
        if not allowed:
            return 1

    if fork:
        # Compare the fetched refs locally; Gitea versions differ in fork compare support.
        total_commits = int(_runbook_git("rev-list", "--count", f"{base}..{head}").strip())
    else:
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
            if not isinstance(pr, dict):
                continue
            pr_head = pr.get("head") or {}
            pr_repo = pr_head.get("repo") or {}
            if fork and (pr_repo.get("full_name") or "").partition("/")[0].casefold() != head_owner.casefold():
                continue
            if pr_head.get("ref") == branch:
                num = pr.get("number", "?")
                print(f"open PR already exists for head {args.head} (#{num})")
                return 1

    body = _open_body(args) + body_suffix + runbook_suffix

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


def _merged_after_lost_reply(reads: _WaitingReads, pr: str) -> int:
    """After a merge POST with no reply: 0 if the PR reads back merged, 1 if it reads back open and unmerged.
    The read-back itself retries transient errors a few times; if it never answers, say so and fail."""
    for attempt in range(1, REREAD_ATTEMPTS + 1):
        try:
            pr_after = reads.read(_get_pr, pr)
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
        self.refreshed = False

    def read(self, fetch: Callable[[str, str, str, str], ReadResult], ref: str) -> ReadResult:
        while True:
            try:
                return fetch(self.base_url, self.token, self.repo, ref)
            except GiteaAuthError as exc:
                if self.refreshed:
                    raise GiteaAPIError(
                        f"STOP: Gitea refused the token twice (HTTP {exc.code}) on {exc.path}; "
                        "check `git credential fill` / GITEA_TOKEN"
                    ) from None
                self.refreshed = True
                self.token = resolve_token(self.base_url)
                print(f"1 token refresh(es) after HTTP {exc.code}")


def _base_commit_sha(base_url: str, token: str, repo: str, ref: str) -> str:
    path = f"/api/v1/repos/{repo}/branches/{urllib.parse.quote(ref)}"
    code, branch, _ = api_request(base_url, token, "GET", path)
    if code != 200:
        raise GiteaAPIError(f"HTTP {code} on {path}")
    commit = branch.get("commit") if isinstance(branch, dict) else None
    sha = commit.get("id") if isinstance(commit, dict) else None
    if not isinstance(sha, str) or not sha.strip():
        raise GiteaAPIError(f"missing commit SHA for {ref}")
    return sha


def _find_workflow(base_url: str, token: str, repo: str, sha: str) -> str | None:
    """Find a workflow in the complete tree, or raise if it cannot be checked."""
    repo_path = f"/api/v1/repos/{repo}"
    tree_path = f"{repo_path}/git/trees/{urllib.parse.quote(sha, safe='')}?recursive=true"
    code, data, _ = api_request(base_url, token, "GET", tree_path)
    if code != 200:
        raise GiteaAPIError(f"HTTP {code} on {tree_path}")
    if not isinstance(data, dict) or not isinstance(data.get("tree"), list):
        raise GiteaAPIError(f"invalid git tree for {sha}")
    if data.get("truncated", False) is not False:
        raise GiteaAPIError(f"truncated git tree for {sha}")

    for entry in data["tree"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or not entry.get("type"):
            raise GiteaAPIError(f"invalid git tree entry for {sha}")
        if entry["type"] == "tree":
            continue
        path = entry["path"]
        if path.startswith((".gitea/workflows/", ".github/workflows/")) and path.lower().endswith((".yml", ".yaml")):
            return path
        for location in (".forgejo/workflows", ".gitea/scoped_workflows", ".woodpecker"):
            if path == location or path.startswith(f"{location}/"):
                return path
        if path in (".woodpecker.yml", ".woodpecker.yaml", ".drone.yml"):
            return path
    return None


def _head_status_count(base_url: str, token: str, repo: str, sha: str) -> int:
    path = f"/api/v1/repos/{repo}/commits/{sha}/status"
    code, data, _ = api_request(base_url, token, "GET", path)
    if code != 200:
        raise GiteaAPIError(f"HTTP {code} on {path}")
    count = data.get("total_count") if isinstance(data, dict) else None
    if type(count) is not int or count < 0:
        raise GiteaAPIError("invalid head status count")
    statuses = data.get("statuses")
    if statuses is None:
        statuses = []
    if not isinstance(statuses, list):
        raise GiteaAPIError("invalid head status list")
    return max(count, len(statuses))


NO_CI_LIST = "config/gitea-no-ci-repos.txt"


def _no_ci_allowed_repos() -> set[str] | None:
    """The --no-ci opt-in list as committed on origin/main of the checkout that holds this script.

    Never the working tree: on 2026-12-18 a session merged with --no-ci by running this script from an
    unmerged worktree whose list it had just widened. origin/main is shared by every worktree and only
    moves when merged main is fetched. None means it could not be read; the caller stops.
    """
    root = Path(__file__).resolve().parent.parent
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "show", f"origin/main:{NO_CI_LIST}"],
            capture_output=True, text=True, timeout=20, env=env, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return {line.partition("#")[0].strip().casefold() for line in proc.stdout.splitlines()} - {""}


def _merge_without_ci(
    reads: _WaitingReads, pr: str, pr_data: dict[str, Any], sha: str
) -> int:
    allowed_repos = _no_ci_allowed_repos()
    repo = reads.repo
    if allowed_repos is None:
        print(f"STOP: could not read {NO_CI_LIST} from origin/main of this script's checkout; git fetch, then retry")
        return 1
    if repo.casefold() not in allowed_repos:
        print(f"STOP: --no-ci is not allowed for {repo}; add it to {NO_CI_LIST} with a one-line Refinery PR "
              "(read from origin/main, so it counts once merged and fetched)")
        return 1

    base = pr_data.get("base")
    base_ref = base.get("ref") if isinstance(base, dict) else None
    if not isinstance(base_ref, str) or not base_ref.strip():
        print(f"STOP: missing base.ref for PR #{pr}")
        return 1

    try:
        base_sha = reads.read(_base_commit_sha, base_ref)
        for ref, commit_sha in ((base_ref, base_sha), (sha, sha)):
            workflow = reads.read(_find_workflow, commit_sha)
            if workflow:
                print(f"STOP: workflows found at {workflow} on {ref}")
                return 1
    except (GiteaAPIError, ValueError, OSError, http.client.HTTPException) as exc:
        print(f"STOP: could not check workflows: {exc}")
        return 1

    def head_has_no_statuses() -> bool:
        try:
            count = reads.read(_head_status_count, sha)
        except (GiteaAPIError, ValueError, OSError, http.client.HTTPException) as exc:
            print(f"STOP: could not check head statuses: {exc}")
            return False
        if count:
            print(f"STOP: head has {count} CI status(es)")
            return False
        return True

    def recheck() -> bool:
        if not head_has_no_statuses():
            return False
        try:
            current_base_sha = reads.read(_base_commit_sha, base_ref)
        except (GiteaAPIError, ValueError, OSError, http.client.HTTPException) as exc:
            print(f"STOP: could not recheck base {base_ref}: {exc}")
            return False
        if current_base_sha != base_sha:
            print(f"STOP: base {base_ref} moved from {base_sha[:7]} to {current_base_sha[:7]} during the check; run again")
            return False
        return True

    # Re-read just before the POST in case a status has arrived.
    if not head_has_no_statuses() or not recheck():
        return 1
    print("CI was skipped because the PR base and head have no workflows")
    return _attempt_merge(reads, pr, sha, recheck)


def cmd_merge(args: argparse.Namespace, base_url: str, repo: str, token: str) -> int:
    """Merge a PR after checking CI or validating the no-CI opt-in."""
    reads = _WaitingReads(base_url, repo, token)
    pr_data = reads.read(_get_pr, str(args.pr))
    sha = pr_data.get("head", {}).get("sha", "")
    if not sha:
        print(f"STOP: missing head.sha for PR #{args.pr}")
        return 1

    if args.no_ci:
        return _merge_without_ci(reads, str(args.pr), pr_data, sha)

    ci_state = reads.read(_get_commit_status, sha)
    if ci_state == NO_CI_REPORTED:
        print("STOP: no CI reported for this head; wait for CI, or use --no-ci in a repo without workflows")
        return 1
    if ci_state != "success":
        print(f"STOP: CI state is {ci_state}")
        return 1

    return _attempt_merge(reads, str(args.pr), sha)


def cmd_merge_when_ready(args: argparse.Namespace, base_url: str, repo: str, token: str) -> int:
    """Poll each PR until ready to merge, then merge in order. A read that gets no answer while waiting
    (timeout, connection error) is retried until the deadline and counted; the merge POST is never retried blind."""
    reads = _WaitingReads(base_url, repo, token)
    retries = 0
    for pr in args.prs:
        reads.refreshed = False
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
                combined = reads.read(_get_combined_status, sha) if sha and not args.no_ci else {}
                ci_state = _ci_state(combined)
            except GiteaTransientError as exc:
                retries += 1
                print(f"transient: {exc}; retrying")
                mergeable, ci_state, sha = False, "", ""

            if ci_state in FAILED_CI_STATES:
                failed = _failed_contexts(reads, sha, combined.get("statuses"))
                detail = ": " + _redact(", ".join(failed)) if failed else ""
                print(f"PR #{pr_str}: CI {ci_state}{detail}")
                _note_retries(retries)
                return 1

            if mergeable and (args.no_ci or ci_state == "success"):
                if not sha:
                    print(f"STOP: missing head.sha for PR #{pr_str}")
                    rc = 1
                elif args.no_ci:
                    rc = _merge_without_ci(reads, pr_str, pr_data, sha)
                else:
                    rc = _attempt_merge(reads, pr_str, sha)
                if rc != 0:
                    _note_retries(retries)
                    return rc
                break

            now = time.monotonic()
            if now >= end_time:
                no_ci = f": {ci_state}" if ci_state == NO_CI_REPORTED and not args.no_ci else ""
                print(f"DEADLINE waiting for PR #{pr_str}{no_ci}")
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
        if ci_state not in ("", "pending", NO_CI_REPORTED):
            print(ci_state)
            _note_retries(retries)
            # f23: only success exits 0, so `wait-ci && merge` never trusts a failure, error or warning.
            return 0 if ci_state == "success" else 1

        now = time.monotonic()
        if now >= end_time:
            print(f"DEADLINE: {ci_state}" if ci_state == NO_CI_REPORTED else "DEADLINE")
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

    for merge_parser in (p_merge, p_mwr):
        merge_parser.add_argument(
            "--no-ci", action="store_true",
            help="Skip CI only if the PR base and head have no workflows and the head has no statuses",
        )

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
        print(_redact(str(exc)), file=sys.stderr)
        return 1
    except ValueError:
        # A 2xx reply whose body isn't JSON (a proxy page, say). Name nothing but the fact.
        print("Gitea sent a reply that isn't JSON", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
