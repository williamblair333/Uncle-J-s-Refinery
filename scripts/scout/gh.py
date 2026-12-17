"""GitHub facts for the scout, read through `gh api`, or the anonymous REST API when gh has no login.

Every star count, licence, date and URL a message shows comes from here, never from a model.
Each function takes a `run` callable so tests can feed canned responses.

QF Stage 1 X2b: scout runs as agent, which has no GitHub login, and unauthenticated `gh api`
refuses outright (rc 4, "gh auth login"). So when gh isn't authenticated (checked once per
process, i.e. once per run) the same calls go to https://api.github.com anonymously
(60 calls/h, 10 searches/min). Once GitHub says the rate limit is used up, every later call in
the run fails at once without touching the network: no retry loop. The run logs
"rate-limited, N repos left" and the next run carries on.
"""
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

API = "https://api.github.com/"
ANON_TIMEOUT = 30
BODY_CAP = 4 * 1024 * 1024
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
_rate_limited = False
_skipped_repos = set()
_skipped_searches = 0
_REPO_PATH_RE = re.compile(r"repos/([^/]+/[^/]+)")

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


_CRED_RE = re.compile(r"(gh[pousr]_|github_pat_)[A-Za-z0-9_]+"
                      r"|(authorization[:=\s]+(?:(?:bearer|token|basic)\s+)?|(?:bearer|token)[:=\s]+)\S+",
                      re.IGNORECASE)


def _clean_error(s: str) -> str:
    first = next((ln for ln in (s or "").splitlines() if ln.strip()), "")
    first = _CRED_RE.sub(lambda m: (m.group(2) or "") + "<redacted>", first)
    return _CTRL_RE.sub("", first)[:STDERR_CAP]


def last_error() -> str:
    return _last_error


def rate_limited() -> bool:
    return _rate_limited


def skipped() -> tuple:
    """(repos, searches) this run couldn't look at because the rate limit was used up."""
    return len(_skipped_repos), _skipped_searches


def _note_skip(args: list) -> None:
    global _skipped_searches
    path = next((a for a in args[1:] if "/" in a and not a.startswith("Accept")), "")
    m = _REPO_PATH_RE.match(path)
    if m:
        _skipped_repos.add(m.group(1).lower())
    elif path.startswith("search/"):
        _skipped_searches += 1


def _limit_hit(why: str) -> None:
    global _rate_limited, _last_error
    _rate_limited = True
    _last_error = _clean_error("rate-limited: " + why)


_ALLOWED_HEADERS = {("Accept", "application/vnd.github.raw")}   # the only -H scout sends (readme)


class _StayOnApi(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only within https://api.github.com/ (a renamed repo answers 301 there)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not urllib.parse.urljoin(req.full_url, newurl).startswith(API):
            raise urllib.error.HTTPError(newurl, 599, "redirect off api.github.com refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_open = urllib.request.build_opener(_StayOnApi).open


def _limited_by(code: int, headers, msg: str) -> bool:
    """429 always; 403 by X-RateLimit-Remaining 0, then Retry-After, then the message."""
    if code == 429:
        return True
    if code != 403:
        return False
    return (headers.get("x-ratelimit-remaining") == "0" or headers.get("retry-after") is not None
            or "rate limit" in msg.lower())


def _parse(args: list):
    """gh api argv as scout builds it -> (path, query params, extra headers); None if unknown."""
    if not args or args[0] != "api":
        return None
    path, params, headers, i = None, [], {}, 1
    while i < len(args):
        a = args[i]
        if a in ("-X", "-f", "-H"):
            if i + 1 >= len(args):
                return None
            v = args[i + 1]
            if a == "-X" and v != "GET":
                return None
            if a == "-f":
                k, sep, val = v.partition("=")
                if not sep:
                    return None
                params.append((k, val))
            if a == "-H":
                k, sep, val = v.partition(":")
                if not sep or (k.strip(), val.strip()) not in _ALLOWED_HEADERS:
                    return None
                headers[k.strip()] = val.strip()
            i += 2
        elif a.startswith("-") or path is not None:
            return None
        else:
            path = a
            i += 1
    if not path or path.startswith("/") or ".." in path or "://" in path:
        return None
    return path, params, headers


def _anon(args: list) -> tuple:
    """The same call as `gh api`, made anonymously: (0, body) on 2xx; (1, error body) otherwise,
    with the HTTP status in the body's "status" the way gh prints it."""
    global _last_error
    p = _parse(args)
    if p is None:
        _last_error = "anonymous GitHub: unsupported gh api call"
        return 1, ""
    path, params, headers = p
    url = API + urllib.parse.quote(path, safe="/-_.~") + (
        "?" + urllib.parse.urlencode(params) if params else "")
    hdrs = {"Accept": "application/vnd.github+json", "User-Agent": "uj-repo-scout",
            "X-GitHub-Api-Version": "2022-11-28"}
    hdrs.update(headers)
    try:
        with _open(urllib.request.Request(url, headers=hdrs), timeout=ANON_TIMEOUT) as r:
            final = r.geturl() or url
            body = r.read(BODY_CAP + 1)
            exhausted = r.headers.get("x-ratelimit-remaining") == "0"
        if not final.startswith(API):
            _last_error = "anonymous GitHub: answer came from outside api.github.com; refused"
            return 1, ""
    except urllib.error.HTTPError as e:
        try:
            raw = e.read(65536).decode("utf-8", "replace")
        except OSError:
            raw = ""
        try:
            err = json.loads(raw)
        except ValueError:
            err = None
        if not isinstance(err, dict):
            err = {"message": raw[:200]}
        err.setdefault("status", str(e.code))
        msg = str(err.get("message", ""))
        if _limited_by(e.code, e.headers or {}, msg):
            _limit_hit(f"HTTP {e.code}: {msg}")
        else:
            _last_error = _clean_error(f"HTTP {e.code}: {msg}")
        return 1, json.dumps(err)
    except (urllib.error.URLError, OSError, ValueError) as e:
        _last_error = _clean_error(f"anonymous GitHub: {type(e).__name__}")
        return 1, ""
    _last_error = ""
    if exhausted:   # the last answer GitHub allows this hour: stop the rest, whatever this one holds
        _limit_hit("X-RateLimit-Remaining 0")
    if len(body) > BODY_CAP:
        if not _rate_limited:
            _last_error = "anonymous GitHub: response too large"
        return 1, ""
    return 0, body.decode("utf-8", "replace")


def _gh(args: list) -> tuple:
    global _last_error
    if _rate_limited:
        _note_skip(args)   # no network, no retry: the next run carries on
        return 1, ""
    if not is_authenticated():
        rc, out = _anon(args)
        if _rate_limited and rc != 0:
            _note_skip(args)
        return rc, out
    try:
        r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        _last_error = _clean_error(str(e))
        return 1, str(e)
    _last_error = _clean_error(r.stderr or "") if r.returncode != 0 else ""
    if r.returncode != 0 and "rate limit" in (r.stderr or "").lower():
        _limit_hit(_last_error)
        _note_skip(args)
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
        d = json.loads(out)
        return _facts(d) if isinstance(d, dict) else None
    except (ValueError, KeyError, TypeError, AttributeError):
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
    network, auth, or GitHub saying incomplete_results), so callers can tell "nothing found"
    from "couldn't look"."""
    if run is None:
        if not _rate_limited:   # after the stop _gh refuses at once: don't sleep for it
            _pace()
        run = _gh
    rc, out = run(["api", "-X", "GET", "search/repositories",
                   "-f", f"q={query}", "-f", "sort=stars", "-f", f"per_page={limit}"])
    if rc != 0:
        return None
    try:
        body = json.loads(out)
        if body.get("incomplete_results") is True:
            global _last_error
            _last_error = "search incomplete_results (GitHub timed out part of it)"
            return None
        items = body.get("items", [])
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
