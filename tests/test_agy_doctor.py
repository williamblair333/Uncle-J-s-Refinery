"""Exercise the doctor against an isolated Antigravity installation."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "features/antigravity/install_hooks.py"
BASH = shutil.which("bash")


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "test home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "dirname").symlink_to(shutil.which("dirname"))
    (bin_dir / "python3").symlink_to(sys.executable)
    return {**os.environ, "HOME": str(home), "PATH": str(bin_dir)}


@pytest.fixture
def guard_dir(env):
    agy = Path(env["PATH"]) / "agy"
    agy.write_text("#!/bin/sh\nexit 0\n")
    agy.chmod(0o755)
    subprocess.run([sys.executable, INSTALLER], env=env, check=True, capture_output=True)
    return Path(env["HOME"]) / ".gemini/config/refinery-file-guard"


def doctor(env, *args):
    return subprocess.run(
        [BASH, ROOT / "scripts/refinery-doctor.sh", "--check", "agy-file-guard", *args],
        env=env, capture_output=True, text=True,
    )


def test_healthy_guard(env, guard_dir):
    result = doctor(env)
    assert result.returncode == 0
    assert "OK  agy file guard denied the sample read" in result.stderr


@pytest.mark.parametrize("filename", ["agy_file_guard.py", "permissions.json"])
def test_missing_guard_file(env, guard_dir, filename):
    (guard_dir / filename).unlink()
    result = doctor(env)
    assert result.returncode == 1
    assert f"missing {guard_dir / filename}" in result.stderr
    repair = doctor(env, "--fix")
    assert "FIXED  agy file guard denied the sample read after reinstall" in repair.stderr
    assert doctor(env).returncode == 0


def test_guard_allows_denied_path(env, guard_dir):
    (guard_dir / "agy_file_guard.py").write_text("print('{\"decision\": \"allow\"}')\n")
    result = doctor(env)
    assert result.returncode == 1
    assert "guard did not deny read_file" in result.stderr


def test_hook_points_at_missing_script(env, guard_dir):
    hooks = guard_dir.parent / "hooks.json"
    data = json.loads(hooks.read_text())
    hook = data["refinery-file-guard"]["PreToolUse"][0]["hooks"][0]
    hook["command"] = hook["command"].replace("agy_file_guard.py", "missing.py")
    hooks.write_text(json.dumps(data))
    result = doctor(env)
    assert result.returncode == 1
    assert "unexpected refinery-file-guard command" in result.stderr


def test_invalid_policy_is_unhealthy_even_if_guard_returns_deny(env, guard_dir):
    (guard_dir / "permissions.json").write_text("{}")
    result = doctor(env)
    assert result.returncode == 1
    assert "cannot load deny rules" in result.stderr


def test_agy_absent(env):
    result = doctor(env, "--fix")
    assert result.returncode == 0
    assert "INFO  agy not installed" in result.stderr
    assert not (Path(env["HOME"]) / ".gemini").exists()
