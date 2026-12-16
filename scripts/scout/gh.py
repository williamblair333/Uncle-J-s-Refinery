"""GitHub facts for the scout, read only through `gh api`.

Every star count, licence, date and URL a message shows comes from here, never from a model.
Each function takes a `run` callable so tests can feed canned responses.
"""
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field

README_CAP = 20000
SEARCH_INTERVAL = 2.1  # seconds; GitHub allows 30 authenticated searches a minute
UNAUTH_SEARCH_INTERVAL = 6.1  # seconds; GitHub allows 10 unauthenticated searches a minute
STDERR_CAP = 200
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_clock = time.monotonic
_sleep = time.sleep
_last_search = 0.0
_authenticated = None
_last_error = ""

# William 2026-11-13: anything Microsoft posts is the absolute last resort, so the scout never
# surfaces it unless he asks by hand (inbox). GitHub and LinkedIn are Microsoft-owned.
# Matched on the owner only, case-insensitive. Dependencies (Playwright, markitdown) are the
# judge prompt's job: an owner list can't see them.
MICROSOFT_OWNERS = frozenset({
    "microsoft", "azure", "azure-samples", "microsoftdocs", "microsoftedge", "microsoftgraph",
    "officedev", "dotnet", "powershell", "github", "linkedin",
})


def is_microsoft(full_name: str) -> bool:
    return full_name.split("/", 1)[0].lower() in MICROSOFT_OWNERS


@dataclass
class Facts:
    id: int
    full_name: str
    html_url: str
    description: str
    stars: int
    license: str | None
    pushed_at: str
    archived: bool
    fork: bool
    topics: list = field(default_factory=list)


def _check_auth() -> bool:
    if os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"):
        return True
    try:
        r = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=10)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def is_authenticated() -> bool:
    global _authenticated
    if _authenticated is None:
        _authenticated = _check_auth()
    return _authenticated


def _clean_error(s: str) -> str:
    first = next((ln for ln in (s or "").splitlines() if ln.strip()), "")
    return _CTRL_RE.sub("", first)[:STDERR_CAP]


def last_error() -> str:
    return _last_error


def _gh(args: list) -> tuple:
    global _last_error
    try:
        r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        _last_error = _clean_error(str(e))
        return 1, str(e)
    _last_error = _clean_error(r.stderr or "") if r.returncode != 0 else ""
    return r.returncode, r.stdout


def _facts(d: dict) -> Facts:
    lic = d.get("license") or {}
    return Facts(
        id=int(d["id"]),
        full_name=d["full_name"],
        html_url=d.get("html_url", ""),
        description=d.get("description") or "",
        stars=int(d.get("stargazers_count", 0)),
        license=lic.get("spdx_id") if isinstance(lic, dict) else None,
        pushed_at=d.get("pushed_at") or "",
        archived=bool(d.get("archived")),
        fork=bool(d.get("fork")),
        topics=list(d.get("topics") or []),
    )


def repo_facts(full_name: str, run=_gh):
    rc, out = run(["api", f"repos/{full_name}"])
    if rc != 0:
        return None
    try:
        return _facts(json.loads(out))
    except (ValueError, KeyError, TypeError):
        return None


def _pace() -> None:
    """Keep real searches under GitHub's search rate limit (30/min auth, 10/min unauth)."""
    global _last_search
    interval = SEARCH_INTERVAL if is_authenticated() else UNAUTH_SEARCH_INTERVAL
    wait = interval - (_clock() - _last_search)
    if wait > 0:
        _sleep(wait)
    _last_search = _clock()


def search_checked(query: str, limit: int = 10, run=None):
    """Search repositories. Returns None when the search itself failed (rate limit,
    network, auth), so callers can tell "nothing found" from "couldn't look"."""
    if run is None:
        _pace()
        run = _gh
    rc, out = run(["api", "-X", "GET", "search/repositories",
                   "-f", f"q={query}", "-f", "sort=stars", "-f", f"per_page={limit}"])
    if rc != 0:
        return None
    try:
        items = json.loads(out).get("items", [])
        facts = [_facts(i) for i in items]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return [f for f in facts if not f.archived and not f.fork and not is_microsoft(f.full_name)]


def search(query: str, limit: int = 10, run=None) -> list:
    return search_checked(query, limit, run) or []


def latest_release(full_name: str, run=_gh):
    """published_at of the latest release; "" when the repo has none (HTTP 404); None when gh failed.

    The caller retries a None on its next run and treats "" as a checked answer (q114).
    """
    rc, out = run(["api", f"repos/{full_name}/releases/latest"])
    try:
        body = json.loads(out)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    if rc != 0:
        # gh api prints the error body on stdout: {"message": "Not Found", "status": "404"}.
        return "" if str(body.get("status")) == "404" else None
    return body.get("published_at") or ""


def readme(full_name: str, run=_gh) -> str:
    rc, out = run(["api", f"repos/{full_name}/readme",
                   "-H", "Accept: application/vnd.github.raw"])
    if rc != 0:
        return ""
    return out[:README_CAP]
