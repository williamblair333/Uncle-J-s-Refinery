"""Tests for scripts/host_report.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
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
