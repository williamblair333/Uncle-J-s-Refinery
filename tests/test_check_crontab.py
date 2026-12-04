"""check-crontab.sh: a crontab binary that has lost setgid/setuid is caught before install.sh dies on it.

tc-vmh-02 (2026-12-01): /usr/bin/crontab was root:root without setgid after a restore; install.sh stopped at its
first cron job ("mkstemp: Permission denied") and skipped every later step. Hand-back bug 3.
"""
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
CHECK = REPO / "scripts" / "check-crontab.sh"

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="root passes by design")


def _run(binary):
    env = {**os.environ, "CRONTAB_BIN": str(binary)}
    return subprocess.run(["bash", str(CHECK)], env=env, capture_output=True, text=True)


def _fake(tmp_path, mode):
    b = tmp_path / "crontab"
    b.write_text("#!/bin/sh\nexit 0\n")
    b.chmod(mode)
    return b


def test_plain_binary_fails_with_the_fix(tmp_path):
    r = _run(_fake(tmp_path, 0o755))
    assert r.returncode == 1
    assert "mkstemp: Permission denied" in r.stderr
    assert "chmod g+s" in r.stderr


def test_setgid_binary_passes(tmp_path):
    r = _run(_fake(tmp_path, 0o2755))
    assert r.returncode == 0, r.stderr
    assert "crontab usable" in r.stdout


def test_setuid_binary_passes(tmp_path):
    r = _run(_fake(tmp_path, 0o4755))
    assert r.returncode == 0, r.stderr


def test_missing_binary_fails(tmp_path):
    r = _run(tmp_path / "nope")
    assert r.returncode == 1
    assert "not installed" in r.stderr


def test_install_skips_cron_step_instead_of_aborting():
    # The guard must wrap the whole loop, so a failed check skips it and the script carries on.
    text = (REPO / "install.sh").read_text()
    start = text.index('if ! bash "$STACK_ROOT/scripts/check-crontab.sh"; then')
    loop = text.index('install_cron "$tag" "$line"', start)
    end = text.index("\nfi\n", loop)
    assert start < loop < end
