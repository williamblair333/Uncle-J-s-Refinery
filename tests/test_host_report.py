"""Tests for scripts/host_report.py."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "host_report.py"


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _init_origin_and_work(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create a local bare origin, a seed clone, and a working copy with behind=2, ahead=1, unpushed=1, dirty=1."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)

    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(bare), str(seed)], check=True, capture_output=True)
    _git(seed, "config", "user.name", "Test")
    _git(seed, "config", "user.email", "test@example.com")
    (seed / "README.md").write_text("init\n", encoding="utf-8")
    _git(seed, "add", "README.md")
    _git(seed, "commit", "-m", "c1")
    _git(seed, "push", "-u", "origin", "main")

    work = tmp_path / "work"
    subprocess.run(["git", "clone", str(bare), str(work)], check=True, capture_output=True)
    _git(work, "config", "user.name", "Test")
    _git(work, "config", "user.email", "test@example.com")

    # Advance origin/main by 2 commits via seed.
    for i in (2, 3):
        (seed / "README.md").write_text(f"c{i}\n", encoding="utf-8")
        _git(seed, "commit", "-am", f"c{i}")
    _git(seed, "push", "origin", "main")

    # Fetch from local bare path into work, then make 1 local unpushed commit + 1 dirty + 1 untracked.
    _git(work, "fetch", "origin", "main")
    (work / "local.txt").write_text("ahead1\n", encoding="utf-8")
    _git(work, "add", "local.txt")
    _git(work, "commit", "-m", "w1")

    (work / "README.md").write_text("dirty\n", encoding="utf-8")
    (work / "untracked.txt").write_text("ignored\n", encoding="utf-8")
    return bare, seed, work


def _run_script(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOST_REPORT_ROOT"] = str(root)
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
    )


def test_print_only_and_report_fields(tmp_path: Path) -> None:
    _, _, work = _init_origin_and_work(tmp_path)

    res = _run_script(work, "--print")
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)

    assert data["host"] == socket.gethostname()
    assert data["head"] == _git(work, "rev-parse", "--short", "HEAD")
    assert data["branch"] == "main"
    assert isinstance(data["time"], str) and "T" in data["time"]
    assert data["behind"] == 2
    assert data["ahead"] == 1
    assert data["origin_main_as_of"] == _git(work, "log", "-1", "--format=%cI", "origin/main")
    assert data["dirty"] == 1
    assert data["unpushed"] == 1
    assert "fetch" not in data

    assert not (work / "state" / "host-reports").exists()


def test_writes_atomic_report_without_tmp_leftover(tmp_path: Path) -> None:
    _, _, work = _init_origin_and_work(tmp_path)

    res = _run_script(work)
    assert res.returncode == 0, res.stderr
    stdout_data = json.loads(res.stdout)

    report_dir = work / "state" / "host-reports"
    report_file = report_dir / f"{socket.gethostname()}.json"
    assert report_file.is_file()
    assert json.loads(report_file.read_text(encoding="utf-8")) == stdout_data
    assert list(report_dir.glob("*.tmp")) == []


def test_no_upstream_branch_reports_zero_unpushed(tmp_path: Path) -> None:
    _, _, work = _init_origin_and_work(tmp_path)
    _git(work, "checkout", "-b", "local-only")

    res = _run_script(work, "--print")
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["branch"] == "local-only"
    assert data["unpushed"] == 0


def test_disabled_features_switch_off(tmp_path: Path) -> None:
    _, _, work = _init_origin_and_work(tmp_path)
    state_dir = work / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "disabled-features").write_text("host-report\n", encoding="utf-8")

    res = _run_script(work)
    assert res.returncode == 0
    assert res.stdout.strip() == "switched off by state/disabled-features (host-report)"
    assert not (state_dir / "host-reports").exists()


def test_non_git_root_exits_2(tmp_path: Path) -> None:
    nongit = tmp_path / "not-a-repo"
    nongit.mkdir()

    res = _run_script(nongit)
    assert res.returncode == 2


def test_fetch_failure_records_failed_and_carries_on(tmp_path: Path) -> None:
    _, _, work = _init_origin_and_work(tmp_path)
    _git(work, "remote", "set-url", "origin", str(tmp_path / "missing-origin.git"))

    res = _run_script(work, "--fetch", "--print")
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["fetch"] == "failed"
    assert data["behind"] == 2


@pytest.fixture
def host_report(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    import host_report

    return host_report


@pytest.fixture
def report_checkout(tmp_path, monkeypatch):
    _, _, work = _init_origin_and_work(tmp_path)
    monkeypatch.setenv("HOST_REPORT_ROOT", str(work))
    monkeypatch.setenv("GITEA_URL", "https://gitea.example/")
    monkeypatch.delenv("HOST_STATUS_REPO", raising=False)
    monkeypatch.setenv("GITEA_TOKEN", "secret-test-token")
    return work


@pytest.mark.parametrize(("get_status", "method"), [(404, "POST"), (200, "PUT")])
def test_push_writes_exact_report(host_report, report_checkout, monkeypatch, capsys, get_status, method):
    monkeypatch.delenv("GITEA_URL")
    _git(report_checkout, "remote", "set-url", "origin", "git@gitea.example:bill/refinery.git")
    if method == "PUT":
        monkeypatch.setenv("HOST_STATUS_REPO", "fleet/reports")
    repo = "fleet/reports" if method == "PUT" else "bill/host-status"
    calls = []

    def api(base_url, token, verb, path, payload=None, allow_error_status=False):
        assert base_url == "https://gitea.example"
        assert token == "secret-test-token"
        assert path == f"/api/v1/repos/{repo}/contents/{socket.gethostname()}.json"
        calls.append((verb, payload))
        if verb == "GET":
            assert allow_error_status
            return get_status, {"sha": "old-sha"} if get_status == 200 else None, ""
        return 201 if verb == "POST" else 200, {}, ""

    monkeypatch.setattr(host_report, "api_request", api, raising=False)
    assert host_report.main(["--push"]) == 0
    local = (report_checkout / f"state/host-reports/{socket.gethostname()}.json").read_bytes()
    report = json.loads(local)
    body = {
        "content": base64.b64encode(local).decode(),
        "message": f"host-report: {report['host']} {report['time']}",
    }
    if method == "PUT":
        body["sha"] = "old-sha"
    assert calls == [("GET", None), (method, body)]
    assert capsys.readouterr().out.encode() == local


@pytest.mark.parametrize("raises", [False, True])
def test_push_failure_keeps_local_report(host_report, report_checkout, monkeypatch, capsys, raises):
    def api(base_url, token, method, path, payload=None, allow_error_status=False):
        if method == "GET":
            return 404, None, ""
        if raises:
            raise RuntimeError(f"HTTP 500 for {token}\nsecond line")
        return 500, None, token

    monkeypatch.setattr(host_report, "api_request", api, raising=False)
    assert host_report.main(["--push"]) == 1
    assert (report_checkout / f"state/host-reports/{socket.gethostname()}.json").is_file()
    captured = capsys.readouterr()
    assert "secret-test-token" not in captured.out + captured.err
    assert "500" in captured.err
    assert len(captured.err.splitlines()) == 1


def test_push_switch_off(host_report, report_checkout, monkeypatch, capsys):
    (report_checkout / "state").mkdir()
    (report_checkout / "state/disabled-features").write_text("host-report\n")

    def no_request(*args, **kwargs):
        pytest.fail("off switch must prevent requests")

    monkeypatch.setattr(host_report, "api_request", no_request, raising=False)
    assert host_report.main(["--push"]) == 0
    assert "switched off" in capsys.readouterr().out
    assert not (report_checkout / "state/host-reports").exists()


@pytest.fixture
def fake_crontab(tmp_path, monkeypatch):
    fake = tmp_path / "crontab"
    fake.write_text(
        '#!/bin/sh\n'
        'printf "%s\\n" "$1" >> "$CRON_CALLS"\n'
        'case "$1" in\n'
        '  -l) if [ -n "$CRON_LIST_STATUS" ]; then\n'
        '        printf "%s" "$CRON_LIST_ERROR" >&2\n'
        '        exit "$CRON_LIST_STATUS"\n'
        '      fi\n'
        '      cat "$CRON_JOBS" ;;\n'
        '  -) cat > "$CRON_JOBS" ;;\n'
        '  *) exit 1 ;;\n'
        'esac\n'
    )
    fake.chmod(0o755)
    calls, jobs = tmp_path / "cron-calls", tmp_path / "cron-jobs"
    monkeypatch.setenv("CRON_CALLS", str(calls))
    monkeypatch.setenv("CRON_JOBS", str(jobs))
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    return calls, jobs


def _expected_cron(root):
    command = (
        f"cd {shlex.quote(str(root.resolve()))} && {shlex.quote(sys.executable)} scripts/host_report.py --fetch --push "
        ">> state/host-report.log 2>&1 # uncle-j-host-report\n"
    )
    sleep = shlex.quote(shutil.which("sleep") or "/bin/sleep")
    return f"17 3 * * * {command}@reboot {sleep} 180 && {command}"


def test_print_cron_is_read_only(tmp_path, fake_crontab):
    calls, jobs = fake_crontab
    root = tmp_path / "checkout with spaces"
    root.mkdir()
    result = _run_script(root, "--print-cron")
    assert result.returncode == 0, result.stderr
    assert result.stdout == _expected_cron(root)
    assert not calls.exists()
    assert not jobs.exists()
    assert not (root / "state").exists()


@pytest.fixture
def cron_checkout(tmp_path, monkeypatch, host_report):
    monkeypatch.setenv("HOST_REPORT_ROOT", str(tmp_path))
    monkeypatch.setattr(host_report, "__file__", str(tmp_path / "scripts/host_report.py"))
    return tmp_path


def test_install_cron_is_idempotent(cron_checkout, fake_crontab, host_report):
    calls, jobs = fake_crontab
    prefix = b"MAILTO=william\r\n5 2 * * * other \xff # uncle-j-host-report\r\n"
    suffix = b"6 2 * * * another # uncle-j-host-report trailing comment\r\n"
    jobs.write_bytes(
        prefix + b"# >>> uncle-j-host-report\r\nold job\r\n# <<< uncle-j-host-report\r\n" + suffix
    )
    expected = (
        prefix + b"# >>> uncle-j-host-report\n" + _expected_cron(cron_checkout).encode()
        + b"# <<< uncle-j-host-report\n" + suffix
    )
    for _ in range(2):
        assert host_report.main(["--install-cron"]) == 0
        assert jobs.read_bytes() == expected
    assert calls.read_text().splitlines() == ["-l", "-", "-l"]


@pytest.mark.parametrize("stderr", ["", "no crontab for test\n"])
def test_install_cron_on_fresh_host(cron_checkout, fake_crontab, host_report, monkeypatch, stderr):
    calls, jobs = fake_crontab
    monkeypatch.setenv("CRON_LIST_STATUS", "1")
    monkeypatch.setenv("CRON_LIST_ERROR", stderr)
    assert host_report.main(["--install-cron"]) == 0
    assert _expected_cron(cron_checkout).encode() in jobs.read_bytes()
    assert calls.read_text().splitlines() == ["-l", "-"]


@pytest.mark.parametrize(("status", "stderr"), [(1, "permission denied"), (2, "no crontab for test")])
def test_install_cron_list_failure(cron_checkout, fake_crontab, host_report, monkeypatch, capsys, status, stderr):
    calls, jobs = fake_crontab
    monkeypatch.setenv("CRON_LIST_STATUS", str(status))
    monkeypatch.setenv("CRON_LIST_ERROR", stderr)
    assert host_report.main(["--install-cron"]) == 1
    assert stderr in capsys.readouterr().err
    assert calls.read_text().splitlines() == ["-l"]
    assert not jobs.exists()


def test_install_cron_refuses_script_outside_checkout(tmp_path, fake_crontab):
    calls, _ = fake_crontab
    result = _run_script(tmp_path, "--install-cron")
    assert result.returncode == 2
    assert str(tmp_path / "scripts/host_report.py") in result.stderr
    assert not calls.exists()
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize("repo_status", [200, 401, 404, 500])
def test_read_all(host_report, report_checkout, monkeypatch, capsys, repo_status):
    config = report_checkout / "config"
    config.mkdir()
    hosts = "dma64 # primary\ntc-vmh-02\n\n# spare\ntc-vmh-03\nlvo-330\n"
    (config / "hosts.txt").write_text(hosts)
    now = datetime.now(timezone.utc)
    healthy = {"time": now.isoformat(), "behind": 5, "dirty": 0, "unpushed": 0}
    unhealthy = {
        "time": (now - timedelta(days=8)).isoformat(), "behind": 6, "dirty": 2, "unpushed": 1
    }
    calls = []
    repo = "/api/v1/repos/bill/host-status"

    def api(base_url, token, method, path, payload=None, allow_error_status=False):
        assert base_url == "https://gitea.example"
        assert method == "GET"
        calls.append(path)
        if path == repo:
            return repo_status, {}, ""
        host = path.removeprefix(f"{repo}/contents/").removesuffix(".json")
        if host == "tc-vmh-03":
            return 404, None, ""
        report = {"dma64": healthy, "tc-vmh-02": unhealthy, "lvo-330": healthy}[host]
        return 200, {"content": base64.b64encode(json.dumps(report).encode()).decode()}, ""

    monkeypatch.setattr(host_report, "api_request", api, raising=False)
    assert host_report.main(["--read-all"]) == (0 if repo_status == 200 else 2)
    captured = capsys.readouterr()
    assert calls[:4] == [
        f"{repo}/contents/dma64.json", f"{repo}/contents/tc-vmh-02.json",
        f"{repo}/contents/tc-vmh-03.json", repo,
    ]
    if repo_status == 200:
        assert calls[4:] == [f"{repo}/contents/lvo-330.json"]
        assert captured.out.splitlines() == [
            "dma64 OK",
            "tc-vmh-02 WARN behind origin/main by 6, unpushed 1, dirty 2, report older than 7 days",
            "tc-vmh-03 WARN missing",
            "lvo-330 OK",
        ]
        assert captured.err == ""
    else:
        assert f"HTTP {repo_status}" in captured.err


def test_read_all_continues_after_host_errors(host_report, report_checkout, monkeypatch, capsys):
    config = report_checkout / "config"
    config.mkdir()
    (config / "hosts.txt").write_text("broken\ntimeout\nhealthy\n")
    report = {"time": datetime.now(timezone.utc).isoformat(), "behind": 0, "dirty": 0, "unpushed": 0}

    def api(base_url, token, method, path, **kwargs):
        if path.endswith("/broken.json"):
            return 500, None, ""
        if path.endswith("/timeout.json"):
            raise TimeoutError("timed out")
        assert path.endswith("/healthy.json")
        return 200, {"content": base64.b64encode(json.dumps(report).encode()).decode()}, ""

    monkeypatch.setattr(host_report, "api_request", api)
    assert host_report.main(["--read-all"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "WARN broken unreadable: HTTP 500",
        "WARN timeout unreadable: timed out",
        "healthy OK",
    ]


def test_read_all_missing_host_config(host_report, report_checkout, monkeypatch, capsys):
    def no_token(*args):
        pytest.fail("missing config should be reported before resolving credentials")

    monkeypatch.setattr(host_report, "resolve_token", no_token)
    assert host_report.main(["--read-all"]) == 1
    assert "config/hosts.txt not found" in capsys.readouterr().err


@pytest.mark.parametrize(("initial_status", "conflict"), [(404, 409), (200, 422)])
@pytest.mark.parametrize("retry_status", [200, 409])
def test_push_retries_conflict_once(host_report, report_checkout, monkeypatch, initial_status, conflict, retry_status):
    calls = []

    def api(base_url, token, method, path, payload=None, allow_error_status=False):
        calls.append((method, payload))
        if len(calls) == 1:
            return initial_status, {"sha": "old"}, ""
        if len(calls) == 2:
            return conflict, None, ""
        if len(calls) == 3:
            return 200, {"sha": "fresh"}, ""
        assert len(calls) == 4
        return retry_status, None, ""

    monkeypatch.setattr(host_report, "api_request", api)
    assert host_report.main(["--push"]) == (0 if retry_status == 200 else 1)
    initial_method = "POST" if initial_status == 404 else "PUT"
    assert [method for method, _ in calls] == ["GET", initial_method, "GET", "PUT"]
    assert calls[1][1].get("sha") == ("old" if initial_method == "PUT" else None)
    assert calls[3][1] == {**calls[1][1], "sha": "fresh"}


@pytest.mark.parametrize("stored_matches", [True, False])
def test_push_checks_content_after_lost_reply(host_report, report_checkout, monkeypatch, stored_matches):
    from gitea_pr import GiteaTransientError

    calls = []
    sent = None

    def api(base_url, token, method, path, payload=None, allow_error_status=False):
        nonlocal sent
        calls.append(method)
        if method == "POST":
            sent = payload["content"]
            raise GiteaTransientError("request failed: timed out")
        if sent is None:
            return 404, None, ""
        stored = sent[:20] + "\n" + sent[20:] if stored_matches else "b2xk"
        return 200, {"content": stored}, ""

    monkeypatch.setattr(host_report, "api_request", api)
    assert host_report.main(["--push"]) == (0 if stored_matches else 1)
    assert calls == ["GET", "POST", "GET"]


def _managed(work: Path, home: Path, *entries: str) -> None:
    (work / "config").mkdir(exist_ok=True)
    (work / "config/host-managed-config.txt").write_text("# managed\n" + "".join(e + "\n" for e in entries))


def _run_home(work: Path, home: Path, *args: str, path: str | None = None) -> dict:
    env = os.environ.copy()
    env.update(HOST_REPORT_ROOT=str(work), HOME=str(home))
    if path:
        env["PATH"] = path
    res = subprocess.run([sys.executable, str(SCRIPT), *args], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_config_drift_baseline_change_and_accept(tmp_path: Path) -> None:
    _, _, work = _init_origin_and_work(tmp_path)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    managed = home / ".claude/CLAUDE.md"
    managed.write_text("v1\n")
    _managed(work, home, "~/.claude/CLAUDE.md", "~/.claude/settings.json")

    first = _run_home(work, home)
    assert first["config_baseline"] == "created"
    assert first["config_checked"] == 2 and first["config_drift"] == []
    baseline = work / "state/host-config-baseline" / f"{socket.gethostname()}.json"
    assert baseline.stat().st_mode & 0o777 == 0o600
    assert json.loads(baseline.read_text())["~/.claude/settings.json"] == "missing"

    assert _run_home(work, home)["config_drift"] == []
    managed.write_text("v2\n")
    changed = _run_home(work, home)
    assert changed["config_drift"] == ["~/.claude/CLAUDE.md"]
    assert _run_home(work, home, "--print")["config_drift"] == ["~/.claude/CLAUDE.md"]

    accepted = _run_home(work, home, "--accept-config")
    assert accepted["config_baseline"] == "accepted" and accepted["config_drift"] == []
    assert _run_home(work, home)["config_drift"] == []


def test_config_hashes_never_leave_the_host(tmp_path: Path) -> None:
    _, _, work = _init_origin_and_work(tmp_path)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude/CLAUDE.md").write_text("v1\n")
    _managed(work, home, "~/.claude/CLAUDE.md")
    report = _run_home(work, home)
    digest = __import__("hashlib").sha256(b"v1\n").hexdigest()[:12]
    saved = (work / "state/host-reports" / f"{socket.gethostname()}.json").read_text()
    assert digest not in json.dumps(report) and digest not in saved
    assert digest in (work / "state/host-config-baseline" / f"{socket.gethostname()}.json").read_text()


def test_print_does_not_create_a_config_baseline(tmp_path: Path) -> None:
    _, _, work = _init_origin_and_work(tmp_path)
    _managed(work, tmp_path, "~/nothing")
    report = _run_home(work, tmp_path, "--print")
    assert report["config_baseline"] == "none"
    assert not (work / "state").exists()


def test_crontab_entry_changes_are_drift(tmp_path: Path, fake_crontab) -> None:
    _, jobs = fake_crontab
    _, _, work = _init_origin_and_work(tmp_path / "repo")
    jobs.write_text("17 3 * * * job\n")
    _managed(work, tmp_path, "crontab")
    assert _run_home(work, tmp_path, path=os.environ["PATH"])["config_baseline"] == "created"
    jobs.write_text("17 3 * * * job\n* * * * * added\n")
    assert _run_home(work, tmp_path, path=os.environ["PATH"])["config_drift"] == ["crontab"]


def test_unreadable_baseline_is_drift(tmp_path: Path) -> None:
    _, _, work = _init_origin_and_work(tmp_path)
    _managed(work, tmp_path, "~/nothing")
    baseline = work / "state/host-config-baseline" / f"{socket.gethostname()}.json"
    baseline.parent.mkdir(parents=True)
    baseline.write_text("not json")
    assert _run_home(work, tmp_path)["config_drift"] == ["(baseline unreadable)"]


def test_read_all_reason_names_changed_config(host_report) -> None:
    now = datetime.now(timezone.utc)
    report = {"time": now.isoformat(), "behind": 0, "dirty": 0, "unpushed": 0,
              "config_drift": ["crontab"]}
    data = {"content": base64.b64encode(json.dumps(report).encode()).decode()}
    assert host_report.report_reasons(data, now) == ["config changed: crontab"]


def test_shipped_managed_list_has_no_hosts_or_addresses() -> None:
    import re
    entries = (REPO_ROOT / "config/host-managed-config.txt").read_text().splitlines()
    entries = [e.partition("#")[0].strip() for e in entries if e.partition("#")[0].strip()]
    assert entries and all(e == "crontab" or e.startswith("~/") for e in entries)
    assert not any(re.search(r"[0-9]+\.[0-9]+\.[0-9]+", e) for e in entries)
