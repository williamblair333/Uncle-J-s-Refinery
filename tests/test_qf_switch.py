import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"

_spec = importlib.util.spec_from_file_location("qf_switch", SCRIPTS / "qf_switch.py")
qf_switch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(qf_switch)
is_off = qf_switch.is_off


def _write_disabled(root: Path, content: bytes | str) -> Path:
    state_dir = root / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "disabled-features"
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


def test_is_off_exact_and_whitespace(tmp_path):
    _write_disabled(tmp_path, "other-feature\n  qf-weekly-digest  \n")
    assert is_off("qf-weekly-digest", tmp_path) is True
    assert is_off("other-feature", tmp_path) is True


def test_is_off_rejects_substring_or_prefix(tmp_path):
    _write_disabled(tmp_path, "qf-weekly-digest-extra\nmy-qf-weekly-digest\n")
    assert is_off("qf-weekly-digest", tmp_path) is False


def test_is_off_missing_file(tmp_path):
    assert is_off("qf-weekly-digest", tmp_path) is False


def test_is_off_unreadable_file(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can read chmod 000 files")
    path = _write_disabled(tmp_path, "qf-weekly-digest\n")
    path.chmod(0o000)
    try:
        assert is_off("qf-weekly-digest", tmp_path) is False
    finally:
        path.chmod(0o600)


def test_is_off_invalid_utf8(tmp_path):
    _write_disabled(tmp_path, b"\xff\xfe\xfd\n")
    assert is_off("qf-weekly-digest", tmp_path) is False


@pytest.mark.parametrize(
    "cmd,env_key,tag,extra_env",
    [
        ([sys.executable, str(SCRIPTS / "qf_weekly_digest.py")], None, "qf-weekly-digest", {}),
        ([sys.executable, str(SCRIPTS / "qf_rate_limits.py")], "QF_RL_ROOT", "qf-rate-limits", {"QF_RL_HOME": "{tmp}"}),
        ([sys.executable, str(SCRIPTS / "rotate_state.py")], "QF_ROT_ROOT", "qf-state-rotation", {"QF_ROT_HOME": "{tmp}"}),
        ([sys.executable, str(SCRIPTS / "ci_red_alert.py")], "QF_CI_RED_ALERT_ROOT", "uncle-j-ci-red-alert", {}),
        (["bash", str(SCRIPTS / "qf-drift-audit.sh")], "QF_DRIFT_AUDIT_ROOT", "qf-drift-audit", {"QF_DRIFT_STATE": "{tmp}/qf-state"}),
        (["bash", str(SCRIPTS / "qf-break-glass-audit.sh")], "QF_BREAK_GLASS_AUDIT_ROOT", "qf-break-glass-audit", {"QF_AUDIT_STATE": "{tmp}/qf-state"}),
    ],
)
def test_scripts_skip_when_disabled(tmp_path, cmd, env_key, tag, extra_env):
    _write_disabled(tmp_path, f"{tag}\n")
    env = dict(os.environ)
    for k, v in extra_env.items():
        env[k] = v.format(tmp=tmp_path)
    full_cmd = list(cmd)
    if env_key is None:
        full_cmd.extend(["--root", str(tmp_path), "--home", str(tmp_path)])
    else:
        env[env_key] = str(tmp_path)

    result = subprocess.run(full_cmd, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert f"switched off by state/disabled-features ({tag})" in result.stdout.splitlines()


@pytest.mark.parametrize(
    "cmd,env_key,tag",
    [
        ([sys.executable, str(SCRIPTS / "qf_weekly_digest.py"), "--print-cron"], None, "qf-weekly-digest"),
        ([sys.executable, str(SCRIPTS / "qf_rate_limits.py"), "--print-cron"], "QF_RL_ROOT", "qf-rate-limits"),
        ([sys.executable, str(SCRIPTS / "rotate_state.py"), "--print-cron"], "QF_ROT_ROOT", "qf-state-rotation"),
        (["bash", str(SCRIPTS / "qf-drift-audit.sh"), "--print-cron"], "QF_DRIFT_AUDIT_ROOT", "qf-drift-audit"),
    ],
)
def test_print_cron_not_skipped_when_disabled(tmp_path, cmd, env_key, tag):
    _write_disabled(tmp_path, f"{tag}\n")
    env = dict(os.environ)
    full_cmd = list(cmd)
    if env_key is None:
        full_cmd.extend(["--root", str(tmp_path)])
    else:
        env[env_key] = str(tmp_path)

    result = subprocess.run(full_cmd, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert f"# {tag}" in result.stdout
    assert "switched off" not in result.stdout
