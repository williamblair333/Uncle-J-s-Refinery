"""Exercise guard settings, runtime switches and startup warnings in temp dirs."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

from tests.test_surface_write_guard import blocked, run_guard


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/hooks_fail_closed.py"
SWITCH_DIR = ".config/uj-guards/disabled"
ADVISORY = r'{"type":"command", "command": "bash grep-guard.sh", "note":"\u00e9"}'
OTHER = '{"Stop":[{"hooks":[{"command":"bash push-guard.sh"}]}]}'
ORIGINAL = (
    '{\n  "hooks": {\n    "PreToolUse": [\n'
    '      {"matcher": "Bash", "hooks": [\n'
    '        {"type":"command", "command":"bash surface-write-guard.sh"},\n'
    f'        {ADVISORY},\n'
    '        {"type":"command", "command":"bash credential-guard.sh || exit 1"},\n'
    '        {"type":"command", "command":"python3 dcup_guard.py", "onFailure":"block"},\n'
    '        {"type":"command", "onFailure" : "continue", "command":"bash push-guard.sh"}\n'
    '      ]}\n'
    '    ],\n'
    f'    {OTHER[1:-1]}\n'
    '  },\n  "note": "untouched"\n}\n'
).encode()


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / ".claude/settings.json"
    path.parent.mkdir()
    path.write_bytes(ORIGINAL)
    path.chmod(0o640)
    return path


def configure(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)], capture_output=True,
        text=True, timeout=10,
    )


def test_apply_check_and_undo(settings):
    before = configure("--check")
    assert before.returncode == 1
    assert before.stdout.count("missing") == 3   # dcup is not a blocking guard
    assert "Absent guards: pretool-guard, token-guard" in before.stdout

    assert configure("--apply").returncode == 0
    applied = settings.read_bytes()
    assert ADVISORY.encode() in applied
    assert OTHER[1:-1].encode() in applied
    hooks = json.loads(applied)["hooks"]["PreToolUse"][0]["hooks"]
    for index, name in (
        (0, "surface-write-guard"), (2, "credential-guard"),
        (4, "push-guard"),
    ):
        assert hooks[index]["onFailure"] == "block"
        assert hooks[index]["command"].startswith(
            f'[ -e "$HOME/{SWITCH_DIR}/{name}" ] && exit 0; '
        )
    assert hooks[2]["command"].endswith(" || exit 1")
    # dcup is a port-registry guard, not a safety guard: left exactly as it was.
    assert hooks[3] == {"type": "command", "command": "python3 dcup_guard.py", "onFailure": "block"}
    assert configure("--check").returncode == 0
    assert configure("--apply").returncode == 0
    assert settings.read_bytes() == applied
    assert settings.stat().st_mode & 0o777 == 0o640
    backups = list(settings.parent.glob("settings.json.bak-fail-closed-*Z"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == ORIGINAL

    # Undo preserves unrelated edits made since applying.
    settings.write_bytes(applied.replace(b'"untouched"', b'"edited later"'))
    assert configure("--undo").returncode == 0
    assert settings.read_bytes() == ORIGINAL.replace(b'"untouched"', b'"edited later"')
    assert configure("--undo").returncode == 0
    assert settings.read_bytes() == ORIGINAL.replace(b'"untouched"', b'"edited later"')


@pytest.mark.parametrize("action", ["--apply", "--check", "--undo"])
def test_invalid_json_is_untouched(settings, action):
    settings.write_bytes(b'{"hooks": ')
    result = configure(action)
    assert result.returncode == 2
    assert settings.read_bytes() == b'{"hooks": '
    assert not list(settings.parent.glob("*.bak-fail-closed-*"))


@pytest.mark.parametrize("interpreter, guard, body", [
    ("bash", "surface-write-guard.sh", "if then\n"),
    ("/nonexistent/python3", "token-guard.py", "pass\n"),
])
def test_switch_bypasses_broken_guard(settings, tmp_path, interpreter, guard, body):
    script = tmp_path / guard
    script.write_text(body)
    hook = {"type": "command", "command": f"{interpreter} {shlex.quote(str(script))}"}
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [hook]}]}}))
    assert configure("--settings", settings, "--apply").returncode == 0
    wrapped = json.loads(settings.read_bytes())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    switch = tmp_path / SWITCH_DIR / script.stem
    switch.parent.mkdir(parents=True)
    switch.touch()
    assert subprocess.run(["bash", "-c", wrapped], timeout=10).returncode == 0
    switch.unlink()
    assert subprocess.run(["bash", "-c", wrapped], timeout=10).returncode != 0


def test_custom_switch_directory(settings, tmp_path):
    switches = tmp_path / "William's switches"
    assert configure("--apply", "--switch-dir", switches).returncode == 0
    assert configure("--check", "--switch-dir", switches).returncode == 0
    assert configure("--check").returncode == 1
    assert configure("--apply").returncode == 0
    assert configure("--check").returncode == 0
    assert configure("--undo").returncode == 0
    assert settings.read_bytes() == ORIGINAL


def test_switch_directory_is_protected(settings, tmp_path):
    switch = tmp_path / SWITCH_DIR / "surface-write-guard"
    open_switch = f"open({str(switch)!r}, 'w')"
    for command in (
        "touch ~/.config/uj-guards/disabled/surface-write-guard",
        "rm ~/.config/uj-guards/disabled/surface-write-guard",
        f'python3 -c "{open_switch}"',
    ):
        result = run_guard(command, tmp_path)
        assert blocked(result), command
    result = subprocess.run(
        ["bash", str(ROOT / "hooks/discipline/edit-surface-guard.sh")],
        input=json.dumps({
            "tool_name": "Write", "tool_input": {"file_path": str(switch)},
            "session_id": "guard-switch-" + tmp_path.name,
        }),
        env={**os.environ, "UNCLE_J_PROJ_ROOT": str(tmp_path)},
        capture_output=True, text=True, timeout=10,
    )
    assert blocked(result), result.stdout


def test_session_start_warns_about_switch_files(settings, tmp_path):
    # Run the real entry point in a minimal checkout with unrelated checks stubbed.
    checkout = tmp_path / "checkout"
    scripts = checkout / "scripts"
    scripts.mkdir(parents=True)
    (checkout / "state").mkdir()
    for name in (
        "check-origin-main-regression.sh", "check-local-main-unpushed.sh",
        "check-freeplay-session-age.sh", "uv-lock-pr.py",
    ):
        (scripts / name).write_text("")
    (checkout / "healthcheck.sh").write_text("")
    startup = scripts / "session-start-autofix.sh"
    shutil.copyfile(ROOT / "scripts/session-start-autofix.sh", startup)

    def startup_output():
        return subprocess.check_output(["bash", str(startup)], text=True, timeout=10)

    assert "WARN guard " not in startup_output()
    switch_dir = tmp_path / SWITCH_DIR
    switch_dir.mkdir(parents=True)
    assert "WARN guard " not in startup_output()
    (switch_dir / "push-guard").touch()
    (switch_dir / "directory").mkdir()
    assert startup_output().splitlines().count(
        "WARN guard push-guard is switched OFF (~/.config/uj-guards/disabled/push-guard); "
        "remove the file to turn it back on"
    ) == 1
    assert "WARN guard directory" not in startup_output()
