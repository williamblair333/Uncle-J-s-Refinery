"""Scout's anonymous GitHub fallback (QF Stage 1 X2b: scout runs as agent, which has no gh login)."""
import email.message
import io
import json
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from scout import gh, run, store  # noqa: E402
from test_scout_run import F, Fake, setup  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(gh, "_authenticated", False)
    monkeypatch.setattr(gh, "_rate_limited", False)
    monkeypatch.setattr(gh, "_skipped_repos", set())
    monkeypatch.setattr(gh, "_skipped_searches", 0)
    monkeypatch.setattr(gh, "_last_error", "")
    monkeypatch.setattr(gh.subprocess, "run",
                        lambda *a, **k: pytest.fail("gh must not run when unauthenticated"))


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _http_error(code, body, remaining=None):
    h = email.message.Message()
    if remaining is not None:
        h["x-ratelimit-remaining"] = remaining
    return urllib.error.HTTPError("https://api.github.com/x", code, "err", h,
                                  io.BytesIO(json.dumps(body).encode()))


def _net(monkeypatch, answer):
    calls = []

    def urlopen(req, timeout):
        calls.append(req)
        r = answer(req)
        if isinstance(r, Exception):
            raise r
        return _Resp(r.encode() if isinstance(r, str) else r)

    monkeypatch.setattr(gh.urllib.request, "urlopen", urlopen)
    return calls


REPO = {"id": 7, "full_name": "o/r", "html_url": "https://github.com/o/r", "description": "d",
        "stargazers_count": 5, "license": {"spdx_id": "MIT"}, "pushed_at": "2026-12-01T00:00:00Z",
        "archived": False, "fork": False, "topics": []}


def test_parse_accepts_scout_shapes_and_refuses_others():
    assert gh._parse(["api", "repos/o/r"]) == ("repos/o/r", [], {})
    assert gh._parse(["api", "-X", "GET", "search/repositories", "-f", "q=a b", "-f", "per_page=5"]) == \
        ("search/repositories", [("q", "a b"), ("per_page", "5")], {})
    assert gh._parse(["api", "repos/o/r/readme", "-H", "Accept: application/vnd.github.raw"]) == \
        ("repos/o/r/readme", [], {"Accept": "application/vnd.github.raw"})
    for bad in (["api", "-X", "POST", "repos/o/r"], ["api", "--paginate", "repos/o/r"],
                ["api", "/repos/o/r"], ["api", "repos/../x"], ["api", "https://evil/x"],
                ["api", "a", "b"], ["repo", "view"], ["api", "-f"]):
        assert gh._parse(bad) is None, bad


def test_unauthenticated_facts_come_from_anonymous_rest(monkeypatch):
    calls = _net(monkeypatch, lambda req: json.dumps(REPO))
    f = gh.repo_facts("o/r")
    assert f.full_name == "o/r" and f.stars == 5
    assert calls[0].full_url == "https://api.github.com/repos/o/r"
    assert calls[0].get_header("User-agent") == "uj-repo-scout"
    assert "Authorization" not in calls[0].headers


def test_anonymous_search_and_readme_urls(monkeypatch):
    calls = _net(monkeypatch, lambda req: json.dumps({"items": [REPO]})
                 if "search" in req.full_url else "# readme")
    assert [x.full_name for x in gh.search_checked("wake word", limit=3, run=gh._gh)] == ["o/r"]
    assert gh.readme("o/r") == "# readme"
    assert calls[0].full_url == ("https://api.github.com/search/repositories?"
                                 "q=wake+word&sort=stars&per_page=3")
    assert calls[1].get_header("Accept") == "application/vnd.github.raw"


def test_anonymous_404_release_is_no_release_not_failure(monkeypatch):
    _net(monkeypatch, lambda req: _http_error(404, {"message": "Not Found"}))
    assert gh.latest_release("o/r") == ""
    assert not gh.rate_limited()


def test_network_failure_is_none_not_limit(monkeypatch):
    _net(monkeypatch, lambda req: urllib.error.URLError("down"))
    assert gh.repo_facts("o/r") is None
    assert gh.latest_release("o/r") is None
    assert not gh.rate_limited()


@pytest.mark.parametrize("code,remaining,msg", [(403, "0", "x"), (429, None, "API rate limit exceeded"),
                                                (403, None, "secondary rate limit")])
def test_rate_limit_stops_every_later_call_without_network(monkeypatch, code, remaining, msg):
    calls = _net(monkeypatch, lambda req: _http_error(code, {"message": msg}, remaining))
    assert gh.repo_facts("o/a") is None
    assert gh.rate_limited()
    assert "rate-limited" in gh.last_error()
    assert gh.repo_facts("o/b") is None
    assert gh.readme("O/B") == ""
    assert gh.search_checked("q", run=gh._gh) is None
    assert len(calls) == 1            # no retry, no further network
    assert gh.skipped() == (2, 1)     # o/a and o/b (case-insensitive), one search


def test_plain_403_is_not_a_rate_limit(monkeypatch):
    _net(monkeypatch, lambda req: _http_error(403, {"message": "Repository access blocked"}, "42"))
    assert gh.repo_facts("o/a") is None
    assert not gh.rate_limited()


def test_auth_is_checked_once_per_run(monkeypatch):
    seen = []
    monkeypatch.setattr(gh, "_authenticated", None)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(gh.subprocess, "run",
                        lambda a, **k: (seen.append(a), subprocess.CompletedProcess(a, 1, "", ""))[1])
    _net(monkeypatch, lambda req: json.dumps(REPO))
    for _ in range(4):
        gh.repo_facts("o/r")
    assert seen == [["gh", "auth", "status"]]


def test_authenticated_gh_rate_limit_also_stops(monkeypatch):
    seen = []
    monkeypatch.setattr(gh, "_authenticated", True)
    monkeypatch.setattr(gh.subprocess, "run", lambda a, **k: (
        seen.append(a), subprocess.CompletedProcess(a, 1, "", "HTTP 403: API rate limit exceeded"))[1])
    assert gh.repo_facts("o/a") is None
    assert gh.repo_facts("o/b") is None
    assert len(seen) == 1 and gh.rate_limited()


def test_run_stops_cleanly_at_the_limit_and_says_how_much_is_left(tmp_path):
    paths = setup(tmp_path, reviewed=True, inbox=("o/r1", "o/r2"))
    fake = Fake(repos=[F(1), F(2)], search=[F(3)])
    searched = []

    def facts(name):   # GitHub runs out on the first lookup
        gh._limit_hit("HTTP 403: API rate limit exceeded")
        gh._note_skip(["api", f"repos/{name}"])
        return None

    deps = fake.deps()
    deps.facts = facts
    deps.search = lambda q: searched.append(q) or []
    run.run_once(paths, deps, "INV")
    log = paths.log.read_text()
    assert "rate-limited, 2 repos left" in log      # o/r1 refused, o/r2 refused (send's lookup is o/... none)
    assert "stopped cleanly, the next run carries on" in log
    assert searched == []                            # discover/top never called GitHub again
    assert not fake.prompts and not fake.sent
    assert store.load_json(paths.rotation, {}) == {}   # no category marked done


def test_discover_partial_search_keeps_category_due(tmp_path):
    paths = setup(tmp_path, reviewed=True)
    fake = Fake(search=[F(3)])
    n = []

    def search(q):
        n.append(q)
        if len(n) == 2:
            gh._limit_hit("HTTP 403: API rate limit exceeded")
            return None
        return [F(3)]

    deps = fake.deps()
    deps.search = search
    run.step_discover(paths, deps, "INV", {"finds": {}}, [], None)
    rot = store.load_json(paths.rotation, {})
    assert not any(v for k, v in rot.items() if k == "voice and wake word")
    assert not fake.prompts


def test_watchlist_limit_unstamps_the_check(tmp_path):
    paths = setup(tmp_path)
    answers = {"finds": {"1": {"full_name": "o/r1", "answer": "maybe", "rung": 1,
                               "answered_at": "2026-09-01T00:00:00Z"}}}
    fake = Fake(repos=[F(1)])
    deps = fake.deps()
    deps.latest_release = lambda n: "2026-10-10T00:00:00Z"

    def readme(n):
        gh._limit_hit("HTTP 403: API rate limit exceeded")
        return ""

    deps.readme = readme
    run.step_watchlist(paths, deps, "INV", answers, [], None)
    assert "watch_checked" not in answers["finds"]["1"]
    assert not fake.prompts
