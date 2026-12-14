"""Tests for the shared dreaming off / not-set-up / on switch."""

import os
from pathlib import Path
import re
import stat
import subprocess

import pytest

REPO = Path(__file__).resolve().parent.parent
DREAM_SH = REPO / "features" / "dreaming" / "dream.sh"
HEALTHCHECK_SH = REPO / "healthcheck.sh"
SWITCHED_OFF_MSG = "dreaming switched off (DREAMING_ENABLED=0 or state/disabled-features)"


def _make_failing_bins(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in ("claude", "curl"):
        tool = bin_dir / name
        tool.write_text("#!/usr/bin/env bash\necho 'unexpected call to " + name + "' >&2\nexit 99\n")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)


def _run_dream_sh(fake_root: Path, fake_bin: Path) -> subprocess.CompletedProcess[str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("UJ_STATE_DIR", "UJ_SECRETS_FILE", "DREAMING_ENABLED")
    }
    env["DREAM_STACK_ROOT"] = str(fake_root)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    return subprocess.run(
        ["bash", str(DREAM_SH)],
        env=env,
        capture_output=True,
        text=True,
    )


def test_dream_sh_off_via_dreaming_env(tmp_path: Path) -> None:
    fake_root = tmp_path / "stack"
    state = fake_root / "state"
    state.mkdir(parents=True)
    (state / "dreaming.env").write_text("DREAMING_ENABLED=0\n")

    fake_bin = tmp_path / "bin"
    _make_failing_bins(fake_bin)

    res = _run_dream_sh(fake_root, fake_bin)
    assert res.returncode == 0, res.stderr
    assert SWITCHED_OFF_MSG in res.stdout
    assert SWITCHED_OFF_MSG in (state / "dreaming.log").read_text()


@pytest.mark.parametrize("dream_python", [None, "/usr/bin/python3"])
def test_dream_python_overrides_only_when_set(tmp_path: Path, monkeypatch, dream_python) -> None:
    """QF f6: uj-notify's clone has no venv, so DREAM_PYTHON names the interpreter there. Unset, the venv is
    still required."""
    fake_root = tmp_path / "stack"
    (fake_root / "state").mkdir(parents=True)
    fake_bin = tmp_path / "bin"
    _make_failing_bins(fake_bin)
    monkeypatch.delenv("DREAM_PYTHON", raising=False)
    if dream_python:
        monkeypatch.setenv("DREAM_PYTHON", dream_python)
    res = _run_dream_sh(fake_root, fake_bin)
    if dream_python is None:
        assert res.returncode == 1
        assert "Stack venv missing" in res.stdout + res.stderr
    else:
        assert "Stack venv missing" not in res.stdout + res.stderr


@pytest.mark.parametrize("override", [None, "/outbox/dream-pending-review"])
def test_dream_pending_dir_default_and_override(override) -> None:
    """QF f6: held playbooks can go to uj-notify's outbox; unset keeps the state dir. The assignment is taken
    from dream.sh itself and evaluated, so the test follows the real line."""
    line = next(l for l in DREAM_SH.read_text().splitlines() if l.startswith("PENDING_DIR="))
    env = {"PATH": os.environ["PATH"], "STATE_DIR": "/state"}
    if override:
        env["DREAM_PENDING_DIR"] = override
    out = subprocess.run(["bash", "-c", f'{line}\nprintf %s "$PENDING_DIR"'], env=env,
                         capture_output=True, text=True, check=True).stdout
    assert out == (override or "/state/dream-pending-review")


def test_dream_sh_off_via_disabled_features(tmp_path: Path) -> None:
    fake_root = tmp_path / "stack"
    state = fake_root / "state"
    state.mkdir(parents=True)
    (state / "disabled-features").write_text("dreaming\n")

    fake_bin = tmp_path / "bin"
    _make_failing_bins(fake_bin)

    res = _run_dream_sh(fake_root, fake_bin)
    assert res.returncode == 0, res.stderr
    assert SWITCHED_OFF_MSG in res.stdout
    assert SWITCHED_OFF_MSG in (state / "dreaming.log").read_text()


@pytest.mark.parametrize(
    ("disabled_text", "env_text", "expected"),
    [
        (None, None, "not-set-up"),
        ("dreaming-other\n", None, "not-set-up"),
        ("dreaming\n", None, "off"),
        ("dreaming\n", "DREAMING_ENABLED=1\n", "off"),
        (None, "DREAMING_ENABLED=0\n", "off"),
        (None, "DREAMING_ENABLED=1\n", "on"),
        (None, "# empty\n", "on"),
    ],
)
def test_healthcheck_dreaming_state(
    tmp_path: Path,
    disabled_text: str | None,
    env_text: str | None,
    expected: str,
) -> None:
    text = HEALTHCHECK_SH.read_text()
    match = re.search(r"(?ms)^dreaming_state\(\)\s*\{.*?^\}", text)
    assert match is not None, "dreaming_state() function not found in healthcheck.sh"
    fn_text = match.group(0)

    fake_root = tmp_path / "stack"
    state = fake_root / "state"
    state.mkdir(parents=True)
    if disabled_text is not None:
        (state / "disabled-features").write_text(disabled_text)
    if env_text is not None:
        (state / "dreaming.env").write_text(env_text)

    env = dict(os.environ)
    env["REPO_ROOT"] = str(fake_root)
    res = subprocess.run(
        ["bash", "-c", f"set -uo pipefail\n{fn_text}\ndreaming_state"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == expected
