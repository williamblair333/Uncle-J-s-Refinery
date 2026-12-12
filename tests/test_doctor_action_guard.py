"""Exercise action-guard registration with isolated user directories."""

import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


def doctor(tmp_path, *args):
    return subprocess.run(
        ["bash", str(ROOT / "scripts/refinery-doctor.sh"), "--check", "action-guard", *args],
        env={**os.environ, "HOME": str(tmp_path), "CLAUDE_HOME": str(tmp_path / "claude")},
        capture_output=True, text=True, timeout=30, cwd=ROOT,
    )


def test_doctor_action_guard(tmp_path):
    base = tmp_path / "claude"
    base.mkdir()
    settings = base / "settings.json"
    link = base / "hooks/guardrails/action-guard.py"
    settings.write_text("{}\n")

    for missing in ("both", "link", "entry"):
        if missing == "link":
            link.unlink()
        elif missing == "entry":
            settings.write_text("{}\n")

        before = settings.read_bytes()
        result = doctor(tmp_path)
        assert result.returncode == 1 and "MIGRATION AVAILABLE" in result.stderr
        assert "--fix --check action-guard" in result.stderr
        assert settings.read_bytes() == before
        assert link.is_symlink() == (missing == "entry")

        assert "FIXED" in doctor(tmp_path, "--fix").stderr
        assert link.is_symlink() and link.resolve() == ROOT / "hooks/guardrails/action-guard.py"
        assert "action-guard.py" in settings.read_text()
        result = doctor(tmp_path)
        assert result.returncode == 0 and "OK" in result.stderr
        assert "action-guard symlinked and in PreToolUse" in result.stderr


@pytest.mark.parametrize("state", ["blocked", "unreadable"])
def test_doctor_leaves_conflicts_untouched(tmp_path, state):
    base = tmp_path / "claude"
    link = base / "hooks/guardrails/action-guard.py"
    link.parent.mkdir(parents=True)
    if state == "blocked":
        link.write_text("custom")
    settings = base / "settings.json"
    original = "{}" if state == "blocked" else "{"
    settings.write_text(original)
    result = doctor(tmp_path, "--fix")
    assert result.returncode == 1 and "INFO" in result.stderr and "FIXED" not in result.stderr
    assert settings.read_text() == original
    assert not link.is_symlink()
    if state == "blocked":
        assert link.read_text() == "custom"


@pytest.mark.parametrize("state", ["installed", "blocked", "unreadable"])
def test_install_section(tmp_path, state):
    script = (ROOT / "install.sh").read_text()
    start = script.index('step "Installing action-guard PreToolUse hook"')
    assert script.index("invention_guard_install.py") < start
    section = script[start:script.index("# --- 5c.", start)]
    stub = """
set -eu
step() { :; }
ok() { echo "OK $*"; }
warn() { echo "WARN $*"; }
python3() {
    [[ "$CLAUDE_HOME" == "$CLAUDE_DIR" && "$1" == "$STACK_ROOT/scripts/action_guard_install.py" &&
       "$2" == install ]] || return 2
    echo "$STATE"
    [[ "$STATE" == installed ]]
}
"""
    result = subprocess.run(
        ["bash", "-c", stub + section],
        env={"HOME": str(tmp_path), "CLAUDE_DIR": str(tmp_path / "claude"),
             "STACK_ROOT": str(ROOT), "STATE": state},
        capture_output=True, text=True, check=True, timeout=10,
    )
    if state == "installed":
        assert "OK action-guard wired into settings.json" in result.stdout
    else:
        assert f"WARN action-guard not installed ({state})" in result.stdout
