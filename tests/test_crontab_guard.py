"""The test run can read the real crontab but not change it (tests/conftest.py, after the 2026-12-05 incident).

The probes below use an option the real crontab rejects harmlessly, so even if the guard were missing they
couldn't change the live table.
"""
import shutil
import subprocess
from pathlib import Path


def test_the_guard_is_the_crontab_tests_find():
    found = Path(shutil.which("crontab") or "")
    assert found.parent.name.startswith("refinery-test-crontab-guard-"), found


def test_a_change_is_refused_loudly():
    r = subprocess.run(["crontab", "--refinery-guard-probe"], capture_output=True, text=True)
    assert r.returncode == 97
    assert "BLOCKED by tests/conftest.py" in r.stderr


def test_reading_passes_through_unchanged():
    real = shutil.which("crontab", path="/usr/local/bin:/usr/bin:/bin")
    if real is None:
        return
    guarded = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    direct = subprocess.run([real, "-l"], capture_output=True, text=True)
    assert (guarded.returncode, guarded.stdout) == (direct.returncode, direct.stdout)
