"""Tests for scripts/scout/gh.py — GitHub facts come only from `gh api`."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from scout import gh  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _gh_path_no_network(monkeypatch):
    """These tests are about the `gh api` path: pretend gh is logged in (else the anonymous
    fallback would reach the real api.github.com), and start each test below the rate limit."""
    monkeypatch.setattr(gh, "_authenticated", True)
    monkeypatch.setattr(gh, "_rate_limited", False)
    monkeypatch.setattr(gh, "_skipped_repos", set())
    monkeypatch.setattr(gh, "_skipped_searches", 0)
    monkeypatch.setattr(gh.urllib.request, "urlopen",
                        lambda *a, **k: pytest.fail("no network in gh tests"))


def _repo(**over):
    d = {
        "id": 1076543210, "full_name": "MadsLorentzen/ai-job-search",
        "html_url": "https://github.com/MadsLorentzen/ai-job-search",
        "description": "AI job application framework", "stargazers_count": 49478,
        "license": {"spdx_id": "MIT"}, "pushed_at": "2026-10-15T16:16:00Z",
        "archived": False, "fork": False, "topics": ["claude-code"],
    }
    d.update(over)
    return d


def _runner(rc, payload):
    calls = []

    def run(args):
        calls.append(args)
        return rc, payload if isinstance(payload, str) else json.dumps(payload)

    run.calls = calls
    return run


def test_repo_facts_maps_fields():
    f = gh.repo_facts("MadsLorentzen/ai-job-search", run=_runner(0, _repo()))
    assert f.stars == 49478
    assert f.license == "MIT"
    assert isinstance(f.id, int) and f.id == 1076543210
    assert f.pushed_at == "2026-10-15T16:16:00Z"


def test_repo_facts_rename_uses_response_name():
    f = gh.repo_facts("old/name", run=_runner(0, _repo(full_name="new/name")))
    assert f.full_name == "new/name"


def test_repo_facts_gh_failure_returns_none():
    assert gh.repo_facts("a/b", run=_runner(1, "")) is None
    assert gh.repo_facts("a/b", run=_runner(0, "not json")) is None


def test_repo_facts_no_license_is_none():
    f = gh.repo_facts("a/b", run=_runner(0, _repo(license=None)))
    assert f.license is None


def test_search_drops_archived_and_forks():
    items = [_repo(id=1), _repo(id=2, archived=True), _repo(id=3, fork=True)]
    run = _runner(0, {"items": items})
    got = gh.search("wake word", limit=10, run=run)
    assert [f.id for f in got] == [1]
    assert "search/repositories" in run.calls[0]


def test_real_search_is_paced_under_rate_limit(monkeypatch):
    # GitHub allows 30 searches a minute; seeding runs ~60 back to back.
    sleeps, clock = [], [100.0]
    monkeypatch.setattr(gh, "_authenticated", True)
    monkeypatch.setattr(gh, "_gh", _runner(0, {"items": []}))
    monkeypatch.setattr(gh, "_clock", lambda: clock[0])
    monkeypatch.setattr(gh, "_sleep", lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(gh, "_last_search", 0.0)
    gh.search("a")
    gh.search("b")
    assert sleeps and abs(sleeps[0] - gh.SEARCH_INTERVAL) < 0.01


def test_search_checked_distinguishes_failure_from_empty():
    assert gh.search_checked("x", run=_runner(0, {"items": []})) == []
    assert gh.search_checked("x", run=_runner(1, "")) is None


def test_latest_release_date_and_none():
    assert gh.latest_release("a/b", run=_runner(0, {"published_at": "2026-10-10T00:00:00Z"})) \
        == "2026-10-10T00:00:00Z"
    assert gh.latest_release("a/b", run=_runner(1, "")) is None


def test_latest_release_404_means_no_releases_not_failure():
    # q114: gh api prints the 404 body on stdout (checked with real gh 12-16). "No releases" is an answer
    # (""), a failed call (rate limit, network, 5xx) is None so the caller retries instead of waiting a week.
    not_found = {"message": "Not Found", "status": "404"}
    assert gh.latest_release("a/b", run=_runner(1, not_found)) == ""
    assert gh.latest_release("a/b", run=_runner(1, {"message": "API rate limit exceeded", "status": "403"})) is None
    assert gh.latest_release("a/b", run=_runner(1, "not json")) is None
    assert gh.latest_release("a/b", run=_runner(0, {"draft": False})) == ""


def test_search_failure_is_empty():
    assert gh.search("x", run=_runner(1, "")) == []


def test_readme_caps_length_and_failure_is_empty():
    assert len(gh.readme("a/b", run=_runner(0, "x" * 50000))) == 20000
    assert gh.readme("a/b", run=_runner(1, "boom")) == ""


def test_search_drops_microsoft_owned_repos():
    # William 2026-11-13: anything Microsoft posts is the absolute last resort.
    items = [_repo(id=1), _repo(id=2, full_name="microsoft/LLMLingua"),
             _repo(id=3, full_name="Azure/azure-mcp"), _repo(id=4, full_name="github/x")]
    got = gh.search("compression", run=_runner(0, {"items": items}))
    assert [f.id for f in got] == [1]


def test_is_microsoft_matches_owner_only_case_insensitive():
    assert gh.is_microsoft("Microsoft/playwright-mcp")
    assert gh.is_microsoft("MicrosoftDocs/mcp")
    assert not gh.is_microsoft("feder-cr/microsoft-free")
    assert not gh.is_microsoft("")


def test_unauthenticated_search_is_paced_at_6_1s(monkeypatch):
    sleeps, clock = [], [100.0]
    monkeypatch.setattr(gh, "_authenticated", False)
    monkeypatch.setattr(gh, "_gh", _runner(0, {"items": []}))
    monkeypatch.setattr(gh, "_clock", lambda: clock[0])
    monkeypatch.setattr(gh, "_sleep", lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(gh, "_last_search", 0.0)
    gh.search("a")
    gh.search("b")
    assert sleeps and sleeps[0] >= 6.1 - 1e-6


def test_authenticated_search_is_paced_at_2_1s(monkeypatch):
    sleeps, clock = [], [100.0]
    monkeypatch.setattr(gh, "_authenticated", True)
    monkeypatch.setattr(gh, "_gh", _runner(0, {"items": []}))
    monkeypatch.setattr(gh, "_clock", lambda: clock[0])
    monkeypatch.setattr(gh, "_sleep", lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(gh, "_last_search", 0.0)
    gh.search("a")
    gh.search("b")
    assert sleeps and abs(sleeps[0] - 2.1) < 0.01


def test_gh_stderr_first_line_logged_without_control_chars(tmp_path, monkeypatch):
    import datetime
    import subprocess
    from scout import run, store

    monkeypatch.setattr(
        gh.subprocess, "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            args=a[0], returncode=1, stdout="",
            stderr="HTTP 403: API rate limit exceeded\x07\x1b[31m\nsecond line",
        ),
    )
    paths = store.Paths(tmp_path)
    (tmp_path / "scout").mkdir()
    (paths.inbox).write_text("- o/r1\n")
    deps = run.Deps(
        facts=gh.repo_facts, search=lambda q: [], readme=lambda n: "",
        ask=lambda p, v: None, send=lambda t, k: None,
        now=datetime.datetime(2026, 10, 17, 4, 15, tzinfo=datetime.timezone.utc),
    )
    run.step_inbox(paths, deps, "INV", {"finds": {}}, [], None)
    log_text = paths.log.read_text()
    assert "HTTP 403: API rate limit exceeded" in log_text
    assert "\x07" not in log_text
    assert "\x1b" not in log_text
    assert "second line" not in log_text


def test_is_authenticated_checks_tokens_and_gh_auth_status(monkeypatch):
    import subprocess

    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    monkeypatch.setattr(gh, "_authenticated", None)
    calls = []
    monkeypatch.setattr(
        gh.subprocess, "run",
        lambda *a, **kw: (calls.append(a[0]), subprocess.CompletedProcess(a[0], 1, "", ""))[1],
    )
    assert gh.is_authenticated() is False
    assert gh.is_authenticated() is False  # cached once per process
    assert len(calls) == 1

    monkeypatch.setattr(gh, "_authenticated", None)
    monkeypatch.setenv("GH_TOKEN", "tok")
    assert gh.is_authenticated() is True
    assert len(calls) == 1  # env token skips subprocess


def test_gh_stderr_is_truncated_to_200_chars(monkeypatch):
    import subprocess

    monkeypatch.setattr(
        gh.subprocess, "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, "", "x" * 250),
    )
    rc, _ = gh._gh(["api", "repos/a/b"])
    assert rc == 1
    assert len(gh.last_error()) == 200
