"""Exercise the detection-only freeplay check without real game sessions."""

import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check-freeplay-session-age.sh"
SINCE = "2026-12-01T09:39:04-05:00"
START = int(datetime.fromisoformat(SINCE).timestamp())
STOPPED = "  stopped   timer     chesslab-overnight.timer\n  stopped   container llama-heretic\n"
NAMES = "chesslab-overnight.timer, llama-heretic"


def _run(env):
    result = subprocess.run(
        ["/bin/bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=12
    )
    assert result.stderr == ""
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    return result.returncode, lines[0]


@pytest.fixture
def freeplay(tmp_path):
    stub = tmp_path / "freeplay"
    argv_log = tmp_path / "argv"
    stub.write_text(
        r"""#!/bin/bash
printf '%s %s\n' "$#" "$*" >> "$STUB_LOG"
case "$1" in
    active)
        if [[ "$STUB_DELAY" != 0 ]]; then exec sleep "$STUB_DELAY"; fi
        exit "$STUB_ACTIVE_RC"
        ;;
    status) printf '%s' "$STUB_STATUS" ;;
    *) exit 99 ;;
esac
"""
    )
    stub.chmod(0o755)

    def run(age=30, *, active_rc=0, status=f"session open since {SINCE}\n{STOPPED}",
            max_age=None, delay=0):
        env = {
            **os.environ,
            "FREEPLAY_BIN": str(stub),
            "FREEPLAY_NOW_EPOCH": str(START + age * 3600),
            "STUB_LOG": str(argv_log),
            "STUB_ACTIVE_RC": str(active_rc),
            "STUB_STATUS": status,
            "STUB_DELAY": str(delay),
        }
        env.pop("FREEPLAY_MAX_AGE_H", None)
        if max_age is not None:
            env["FREEPLAY_MAX_AGE_H"] = max_age
        result = _run(env)
        assert argv_log.read_text().splitlines() == (
            ["1 active"] if active_rc or delay else ["1 active", "1 status"]
        )
        return result

    return run


@pytest.mark.parametrize("override", [False, True])
def test_freeplay_not_installed(tmp_path, override):
    env = {**os.environ, "PATH": str(tmp_path)}
    env.pop("FREEPLAY_BIN", None)
    if override:
        env["FREEPLAY_BIN"] = str(tmp_path / "missing-freeplay")
    assert _run(env) == (0, "SKIP freeplay-not-installed")


def test_inactive_session(freeplay):
    assert freeplay(active_rc=1) == (0, "OK no game session open")


@pytest.mark.parametrize(
    "age,max_age,threshold",
    [(2, None, 24), (30, "48", 48), (7, "08", 8)],
)
def test_young_session(freeplay, age, max_age, threshold):
    assert freeplay(age, max_age=max_age) == (
        0, f"OK game session open {age} h (under {threshold} h)"
    )


@pytest.mark.parametrize("age,max_age", [(30, None), (24, None), (30, "abc"), (30, "0")])
def test_old_session(freeplay, age, max_age):
    assert freeplay(age, max_age=max_age) == (
        1, f"OLD game session open {age} h (since {SINCE}); stopped: {NAMES}"
    )


@pytest.mark.parametrize("header", ["", "session open since unparseable\n"])
def test_unknown_age_warns(freeplay, header):
    assert freeplay(status=header + STOPPED) == (
        1, f"OLD game session open (age unknown); stopped: {NAMES}"
    )


@pytest.mark.skipif(shutil.which("timeout") is None, reason="requires the timeout command")
def test_active_timeout_guard(freeplay):
    """Slow integration test for the 10 s guard, with a 12 s subprocess deadline."""
    assert freeplay(delay=30) == (0, "OK no game session open")


def test_session_start_and_healthcheck_wire_the_check():
    hook = (ROOT / "scripts" / "session-start-autofix.sh").read_text(encoding="utf-8")
    hc = (ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    assert SCRIPT.name in hook
    assert "check_freeplay_session_age()" in hc
    assert "\ncheck_llama_heretic_backend\ncheck_freeplay_session_age\n" in hc
