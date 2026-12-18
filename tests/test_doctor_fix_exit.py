"""refinery-doctor.sh --fix exit status.

--fix used to exit 1 whenever it found a migration, even after applying it, so every
caller had to treat 1 as success (install.sh did; X1 didn't and stopped on a working fix,
2026-12-18). Now --fix re-runs the same checks without --fix after applying: 0 means every
fix held, 1 means something is still pending. Report-only runs are unchanged.
"""

import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCTOR = REPO_ROOT / "scripts" / "refinery-doctor.sh"


def doctor(home: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(DOCTOR), "--check", "claude-md-sync", *args],
        capture_output=True, text=True, timeout=60, cwd=REPO_ROOT,
        env={**os.environ, "HOME": str(home)},
    )


def test_report_only_still_exits_1_when_a_migration_is_pending(tmp_path):
    r = doctor(tmp_path)
    assert r.returncode == 1, r.stderr
    assert "migration(s) available" in r.stdout


def test_fix_exits_0_when_the_fix_held(tmp_path):
    r = doctor(tmp_path, "--fix")
    assert "FIXED" in r.stderr, r.stderr
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DOCTOR: ok" in r.stdout
    assert (tmp_path / ".claude" / "CLAUDE.md").is_file()
    # and a plain check agrees afterwards
    assert doctor(tmp_path).returncode == 0


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores the read-only directory")
def test_fix_exits_1_when_the_fix_did_not_hold(tmp_path):
    claude = tmp_path / ".claude"
    claude.mkdir()
    (claude / "CLAUDE.md").write_text("stale policy\n")
    claude.chmod(0o500)  # the fix can't write its temp file, so the drift stays
    try:
        r = doctor(tmp_path, "--fix")
    finally:
        claude.chmod(0o700)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "still pending after --fix" in r.stdout


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores the read-only directory")
def test_failed_copy_is_a_failed_fix_step(tmp_path):
    tmp_path.chmod(0o500)  # ~/.claude can't be created, so the copy fails
    try:
        r = doctor(tmp_path, "--fix")
    finally:
        tmp_path.chmod(0o700)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FAILED  copy to" in r.stderr
    assert "FIXED" not in r.stderr
    assert "fix step(s) FAILED during --fix" in r.stdout


def test_no_drift_exits_0(tmp_path):
    assert doctor(tmp_path, "--fix").returncode == 0
    r = doctor(tmp_path, "--fix")
    assert r.returncode == 0, r.stderr
    assert "DOCTOR: ok" in r.stdout
