"""Tests for scripts/host_report.py."""

from __future__ import annotations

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


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    for name in ("ssh", "crontab"):
        stub = tmp_path / name
        stub.write_text("#!/bin/sh\nexit 99\n")
        stub.chmod(0o755)


def test_collect(host_report, tmp_path, monkeypatch, capsys):
    _, _, work = _init_origin_and_work(tmp_path)
    monkeypatch.setenv("HOST_REPORT_ROOT", str(work))
    monkeypatch.setattr(host_report, "SSH_TIMEOUT", 1)
    monkeypatch.setattr(socket, "gethostname", lambda: "local")
    (work / "config").mkdir()
    (work / "config/hosts.txt").write_text(
        "local\n# comment\npeer # primary\nalias\n-down\nlost\nslow\njunk\nbig\nbad\nself\nboolean\nold\n"
    )
    reports = work / "state/host-reports"
    reports.mkdir(parents=True)
    (reports / "lost.json").write_text("previous")
    report = dict(host_report.collect_report(work), host="peer", behind=9, config_drift=["crontab"])
    (tmp_path / "ssh").write_text(f"""#!{sys.executable}
import json, sys, time
from pathlib import Path
name = sys.argv[6]
Path(__file__).with_name("called-" + name).touch()
assert sys.argv[1:6] == ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "--"]
assert sys.argv[7:] == ["cd /opt/proj/Uncle-J-s-Refinery && python3 scripts/host_report.py --print --fetch"]
if name == "lost": sys.exit(255)
if name == "old": sys.exit(2)
if name == "slow": time.sleep(5)
if name == "junk": print("garbage")
if name == "big": print(" " * 65536)
data = {report!r}
if name == "boolean": data.update(host=name, dirty=True)
if name == "bad": data.update(host="../escape")
if name == "self": data.update(host="local")
print(json.dumps(dict(data, unknown="ignore")))
""")
    assert host_report.main(["--collect"]) == 0
    assert not (tmp_path / "called-local").exists()
    assert not (tmp_path / "called--down").exists()
    assert not (work / "state/escape.json").exists()
    assert sorted(p.name for p in reports.iterdir()) == ["local.json", "lost.json", "peer.json"]
    assert (reports / "lost.json").read_text() == "previous"
    assert json.loads((reports / "local.json").read_text())["behind"] == 2
    assert json.loads((reports / "peer.json").read_text()) == report
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 12
    assert any("peer" in line and "behind=9" in line and "dirty=1" in line
               and "unpushed=1" in line and report["head"] in line for line in lines)
    assert any("alias" in line and "peer" in line for line in lines)
    assert any("slow" in line and "timeout" in line for line in lines)
    for name in ("lost", "old", "junk", "big", "bad", "self", "boolean", "-down"):
        assert any(name in line and "WARN" in line for line in lines)

    status = json.loads((work / "state/host-collect.json").read_text())
    assert sorted(status) == sorted(["peer", "alias", "lost", "slow", "junk", "big", "bad", "self", "boolean", "old"])
    assert {name for name, entry in status.items() if entry["last_ok"]} == {"peer", "alias"}
    assert status["lost"]["error"] == "SSH connection failed (exit 255)"
    assert {name: entry["same_as"] for name, entry in status.items() if "same_as" in entry} == {"alias": "peer"}


def test_collect_status_keeps_last_success_and_drops_removed_hosts(host_report, tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/hosts.txt").write_text("was-up\nnever\n")
    path = tmp_path / "state/host-collect.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"was-up": {"last_ok": "2026-12-01T00:00:00+00:00"}, "removed": {"last_ok": None}}))

    def down(name):
        raise ValueError("SSH connection failed (exit 255)")

    monkeypatch.setattr(host_report, "read_remote", down)
    host_report.collect_hosts(tmp_path, "local")
    status = json.loads(path.read_text())
    assert sorted(status) == ["never", "was-up"]
    assert status["was-up"]["last_ok"] == "2026-12-01T00:00:00+00:00"
    assert status["never"]["last_ok"] is None
    since = status["never"]["since"]
    assert since == status["never"]["last_try"]
    status["never"]["since"] = "2026-12-02T00:00:00+00:00"
    path.write_text(json.dumps(status))
    host_report.collect_hosts(tmp_path, "local")
    assert json.loads(path.read_text())["never"]["since"] == "2026-12-02T00:00:00+00:00"

    path.write_text("{broken")
    host_report.collect_hosts(tmp_path, "local")
    assert sorted(json.loads(path.read_text())) == ["never", "was-up"]


def test_a_saved_report_counts_as_an_answer_on_the_first_run(host_report, tmp_path, monkeypatch):
    # The worker's finding on #954: a host that is down on the first run after an upgrade was called "never".
    (tmp_path / "config").mkdir()
    (tmp_path / "config/hosts.txt").write_text("was-up\nnever\n")
    reports = tmp_path / "state/host-reports"
    reports.mkdir(parents=True)
    (reports / "was-up.json").write_text(json.dumps({"host": "was-up", "time": "2026-12-22T11:18:33+00:00"}))

    def down(name):
        raise ValueError("SSH connection failed (exit 255)")

    monkeypatch.setattr(host_report, "read_remote", down)
    host_report.collect_hosts(tmp_path, "local")
    status = json.loads((tmp_path / "state/host-collect.json").read_text())
    assert status["was-up"]["last_ok"] == "2026-12-22T11:18:33+00:00"
    assert status["never"]["last_ok"] is None


def test_collect_survives_an_unwritable_status_file(host_report, tmp_path, monkeypatch, capsys):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/hosts.txt").write_text("")
    (tmp_path / "state").write_text("a file where the folder should be")
    host_report.collect_hosts(tmp_path, "local")
    assert "WARN state/host-collect.json" in capsys.readouterr().out


def test_collect_requires_local_report(tmp_path):
    assert _run_script(tmp_path, "--collect").returncode == 1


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
        f"cd {shlex.quote(str(root.resolve()))} && {shlex.quote(sys.executable)} scripts/host_report.py --fetch --collect "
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
        prefix + b"# >>> uncle-j-host-report\r\n" + _expected_cron(cron_checkout).replace(
            "--collect", "--push"
        ).encode() + b"# <<< uncle-j-host-report\r\n" + suffix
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


def test_shipped_managed_list_has_no_hosts_or_addresses() -> None:
    import re
    entries = (REPO_ROOT / "config/host-managed-config.txt").read_text().splitlines()
    entries = [e.partition("#")[0].strip() for e in entries if e.partition("#")[0].strip()]
    assert entries and all(e == "crontab" or e.startswith("~/") for e in entries)
    assert not any(re.search(r"[0-9]+\.[0-9]+\.[0-9]+", e) for e in entries)
