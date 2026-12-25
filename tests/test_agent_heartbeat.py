"""The scout and the gateway leave a heartbeat; healthcheck.sh on the other account reads it."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts/lib"))
from heartbeat import beat  # noqa: E402
from scout import run  # noqa: E402


def check(folder, uptime="5000.1 1"):
    clock = folder.parent / "uptime"
    clock.parent.mkdir(exist_ok=True)
    clock.write_text(uptime)
    source = (ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    body = source[source.index("check_agent_heartbeats() {"):]
    body = body[:body.index("\n}\n") + 3]
    stubs = "".join(f'{name}() {{ echo "{name} $*"; }}\n'
                    for name in ("step", "ok", "warn", "bad", "hint", "record_fail"))
    result = subprocess.run(
        ["bash", "-uc", stubs + body + "check_agent_heartbeats"], text=True, capture_output=True, timeout=20,
        env={**os.environ, "UJ_HEARTBEAT_DIR": str(folder), "UJ_UPTIME_FILE": str(clock)})
    assert result.returncode == 0 and not result.stderr, result.stderr
    return result.stdout


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "outbox/heartbeat"
    path.mkdir(parents=True)
    monkeypatch.setenv("UJ_HEARTBEAT_DIR", str(path))
    return path


def age(path, minutes):
    os.utime(path, (time.time() - minutes * 60,) * 2)


def test_fresh_beats_pass(folder):
    assert beat("repo-scout") and beat("telegram-gateway")
    out = check(folder)
    assert "ok repo-scout reported 0 minutes ago" in out
    assert "ok telegram-gateway reported" in out
    assert "warn" not in out and "bad" not in out


@pytest.mark.parametrize("job,minutes", [("repo-scout", 2900), ("telegram-gateway", 40)])
def test_a_stopped_job_fails(folder, job, minutes):
    beat("repo-scout")
    beat("telegram-gateway")
    age(folder / job, minutes)
    out = check(folder)
    assert f"record_fail agent-heartbeat-{job}" in out and out.count("record_fail") == 1
    assert "not judged yet" in check(folder, "300.5 1")


def test_the_other_account_can_read_it(folder):
    script = "umask 077; exec \"$0\" \"$1\" repo-scout"
    subprocess.run(["bash", "-c", script, sys.executable, str(ROOT / "scripts/lib/heartbeat.py")], check=True, timeout=20)
    assert (folder / "repo-scout").stat().st_mode & 0o777 == 0o640


def test_off_missing_and_errors_are_told_apart(folder):
    beat("telegram-gateway", "off")
    age(folder / "telegram-gateway", 9999)
    out = check(folder)
    assert "ok telegram-gateway is switched off" in out
    assert "warn repo-scout has not reported yet" in out
    beat("repo-scout", "errors in: send")
    assert "warn repo-scout: errors in: send" in check(folder)


def test_no_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("UJ_HEARTBEAT_DIR", str(tmp_path / "none"))
    assert beat("repo-scout") is False
    out = check(tmp_path / "none")
    assert "warn no heartbeat folder" in out
    assert f"(umask 022; mkdir {tmp_path / 'none'})" in out     # that account's umask is 077


def test_a_failed_write_does_not_raise(folder, monkeypatch, capsys):
    def refuse(*args, **kwargs):
        raise PermissionError("no")
    monkeypatch.setattr(Path, "write_text", refuse)
    assert beat("repo-scout") is False
    assert "heartbeat repo-scout" in capsys.readouterr().err


@pytest.mark.parametrize("argv,failed,expected", [
    (["run"], [], "ok\n"),
    (["run"], ["discover", "send"], "errors in: discover, send\n"),
    (["run", "--dry-run"], [], None),
])
def test_scout_run_beats(folder, tmp_path, monkeypatch, argv, failed, expected):
    (tmp_path / "root/state").mkdir(parents=True)
    monkeypatch.setattr(run, "real_deps", lambda root: None)
    monkeypatch.setattr(run.judge, "inventory", lambda root: "")
    monkeypatch.setattr(run, "run_once", lambda *a, **k: failed)
    monkeypatch.setattr(run, "_is_disabled", lambda paths: False)
    try:
        assert run.main([*argv, "--root", str(tmp_path / "root")]) == 0
    finally:
        if run._lock_handle:
            run._lock_handle.close()
            run._lock_handle = None
    stamp = folder / "repo-scout"
    assert (stamp.read_text() if stamp.exists() else None) == expected


@pytest.mark.parametrize("line,expected", [
    ("0 3 1 1 1 python3 /x/scripts/cron_catchup.py", "ok"),      # the agent account's own line
    ("@reboot x # uncle-j-cron-catchup", "ok"),
    ("0 3 1 1 1 true", "warn cron catch-up not installed"),
])
def test_catchup_is_found_by_tag_or_script(tmp_path, line, expected):
    source = (ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    body = source[source.index("check_cron_catchup() {"):]
    body = body[:body.index("\n}\n") + 3]
    stubs = "step() { :; }\nhint() { :; }\nok() { echo ok; }\nwarn() { echo \"warn $1\"; }\ncrontab() { echo \"$LINE\"; }\n"
    result = subprocess.run(["bash", "-c", stubs + body + "check_cron_catchup"], text=True, capture_output=True,
                            env={**os.environ, "LINE": line, "REPO_ROOT": str(tmp_path)}, timeout=20)
    assert result.stdout.startswith(expected), result.stdout + result.stderr
