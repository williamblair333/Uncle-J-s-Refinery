"""Exercise guard settings, runtime switches and startup warnings in temp dirs."""

import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time

import pytest

from tests.test_surface_write_guard import blocked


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
    assert "pretool-guard: 0 entries, 0 fail-closed" in before.stdout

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
            f'[ -f "$HOME/{SWITCH_DIR}/{name}" ] && exit 0; '
        )
    assert hooks[2]["command"].endswith(" || exit 1")
    # dcup is a port-registry guard, not a safety guard: left exactly as it was.
    assert hooks[3] == {"type": "command", "command": "python3 dcup_guard.py", "onFailure": "block"}
    checked = configure("--check")
    assert checked.returncode == 1
    assert "surface-write-guard: 1 entries, 1 fail-closed" in checked.stdout
    assert configure("--apply").returncode == 0
    assert settings.read_bytes() == applied
    assert settings.stat().st_mode & 0o777 == 0o640
    history = settings.with_name(settings.name + ".fail-closed-history.jsonl")
    assert history.stat().st_mode & 0o777 == 0o600
    record, noop = map(json.loads, history.read_text().splitlines())
    assert record["after_hash"] == noop["before_hash"]
    assert len(record["changes"]) == 3
    assert noop["changes"] == []

    # Undo preserves unrelated edits made since applying.
    settings.write_bytes(applied.replace(b'"untouched"', b'"edited later"'))
    assert configure("--undo").returncode == 0
    assert settings.read_bytes() == ORIGINAL.replace(b'"untouched"', b'"edited later"')
    assert not history.exists()
    assert history.with_suffix(".jsonl.undone").is_file()
    assert configure("--undo").returncode == 0
    assert settings.read_bytes() == ORIGINAL.replace(b'"untouched"', b'"edited later"')


@pytest.mark.parametrize("action", ["--apply", "--check", "--undo"])
def test_invalid_json_is_untouched(settings, action):
    settings.write_bytes(b'{"hooks": ')
    result = configure(action)
    assert result.returncode == 2
    assert settings.read_bytes() == b'{"hooks": '
    assert list(settings.parent.iterdir()) == [settings]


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


def test_custom_switch_directory(settings, tmp_path, monkeypatch):
    switches = tmp_path / "William's switches"
    monkeypatch.setenv("UJ_GUARDS_SWITCH_DIR_TEST", "/opt/guard-switch-test")
    assert configure("--apply").returncode == 2
    assert settings.read_bytes() == ORIGINAL
    assert configure("--apply", "--switch-dir", switches).returncode == 2
    monkeypatch.setenv("UJ_GUARDS_SWITCH_DIR_TEST", str(switches))
    assert configure("--apply").returncode == 0
    assert shlex.quote(str(switches / "push-guard")) in json.loads(
        settings.read_bytes()
    )["hooks"]["PreToolUse"][0]["hooks"][4]["command"]
    monkeypatch.delenv("UJ_GUARDS_SWITCH_DIR_TEST")
    assert configure("--apply").returncode == 0
    assert configure("--undo").returncode == 0
    assert settings.read_bytes() == ORIGINAL


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
def test_switch_directory_is_protected_with_clearance(settings, tmp_path, tool):
    switch = tmp_path / SWITCH_DIR / "surface-write-guard"
    session = f"guard-switch-{os.getpid()}-{tmp_path.name}"
    token = Path(f"/tmp/premortem-cleared-{session}")
    token.write_text(json.dumps({"ts": int(time.time()), "status": "PRE-MORTEM-COMPLETE"}))
    try:
        result = subprocess.run(
            ["bash", str(ROOT / "hooks/discipline/edit-surface-guard.sh")],
            input=json.dumps({
                "tool_name": tool,
                "tool_input": {"notebook_path" if tool == "NotebookEdit" else "file_path": str(switch)},
                "session_id": session,
            }),
            env={**os.environ, "UNCLE_J_PROJ_ROOT": str(tmp_path)},
            capture_output=True, text=True, timeout=10,
        )
    finally:
        token.unlink()
    assert blocked(result), result.stdout
    assert "off-switch directory" in result.stdout


def write_commands(settings, *commands):
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [
        {"hooks": [{"command": command} for command in commands]}
    ]}}))


def current_hooks(settings):
    return json.loads(settings.read_bytes())["hooks"]["PreToolUse"][0]["hooks"]


def test_matching_checks_executable_and_script_positions(settings):
    advisory = "bash foo.sh --note surface-write-guard.sh '&&' push-guard.sh # publish-guard.sh"
    real = "bash ~/.claude/hooks/pre-mortem-guard/surface-write-guard.sh"
    broken = "bash 'surface-write-guard.sh"
    write_commands(settings, advisory, real, broken)
    assert configure("--apply").returncode == 0
    first, second, third = current_hooks(settings)
    assert first == {"command": advisory}
    assert second["onFailure"] == "block"
    assert second["command"].endswith(real)
    assert third == {"command": broken}
    checked = configure("--check")
    assert checked.returncode == 1
    assert "PreToolUse[0].hooks[2]: unparseable command" in checked.stdout


def test_two_matching_guards_are_rejected(settings):
    write_commands(settings, "bash push-guard.sh; bash surface-write-guard.sh")
    before = settings.read_bytes()
    result = configure("--apply")
    assert result.returncode == 2
    assert "names multiple guards: push-guard, surface-write-guard" in result.stderr
    assert settings.read_bytes() == before


@pytest.mark.parametrize("action", ["--apply", "--check", "--undo"])
def test_duplicate_json_keys_are_rejected(settings, action):
    before = b'{"nested":[{"command":1,"command":2}]}'
    settings.write_bytes(before)
    result = configure(action)
    assert result.returncode == 2
    assert "duplicate JSON key" in result.stderr
    assert settings.read_bytes() == before


def test_compare_and_swap_keeps_concurrent_edit(settings, monkeypatch):
    spec = importlib.util.spec_from_file_location("hooks_fail_closed", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    concurrent = ORIGINAL.replace(b"untouched", b"concurrent")
    fsync = os.fsync

    def change_after_temp_write(fd):
        fsync(fd)
        settings.write_bytes(concurrent)

    monkeypatch.setattr(module.os, "fsync", change_after_temp_write)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--apply"])
    assert module.main() == 3
    assert settings.read_bytes() == concurrent
    assert list(settings.parent.iterdir()) == [settings]


def test_undo_skips_an_entry_edited_by_hand(settings):
    assert configure("--apply").returncode == 0
    edited = settings.read_bytes().replace(b"bash credential-guard.sh", b"bash credential-guard.sh --edited")
    settings.write_bytes(edited)
    guarded = current_hooks(settings)[2]
    result = configure("--undo")
    assert result.returncode == 0
    assert "Skipped PreToolUse[0].hooks[2]" in result.stdout
    assert current_hooks(settings)[2] == guarded
    expected = json.loads(ORIGINAL)["hooks"]["PreToolUse"][0]["hooks"]
    expected[2] = guarded
    assert current_hooks(settings) == expected


def test_wrapper_migration_and_complete_check(settings):
    names = (
        "surface-write-guard", "pretool-guard", "token-guard", "credential-guard",
        "edit-surface-guard", "session-edit-guard", "push-guard", "delete-guard",
        "publish-guard", "preflight-gate",
    )
    write_commands(settings, *(f"bash {name}.sh" for name in names))
    assert configure("--apply").returncode == 0
    settings.write_bytes(settings.read_bytes().replace(b"[ -f ", b"[ -e ", 1))
    assert configure("--check").returncode == 1
    assert configure("--apply").returncode == 0
    checked = configure("--check")
    assert checked.returncode == 0
    assert checked.stdout.splitlines() == [f"{name}: 1 entries, 1 fail-closed" for name in names]
    hooks = current_hooks(settings)
    hooks.append({"command": "bash push-guard.sh"})
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": hooks}]}}))
    checked = configure("--check")
    assert checked.returncode == 1
    assert "push-guard: 2 entries, 1 fail-closed" in checked.stdout
    assert configure("--apply").returncode == 0
    hooks = current_hooks(settings)[:-1]
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": hooks}]}}))
    checked = configure("--check")
    assert checked.returncode == 1
    assert "push-guard: expected at least 2 entries from the last apply" in checked.stdout


@pytest.mark.skipif(shutil.which("dash") is None, reason="dash is unavailable")
def test_wrapper_runs_under_dash(settings, tmp_path):
    script = tmp_path / "a directory" / "push-guard.sh"
    script.parent.mkdir()
    script.write_text("exit 42\n")
    write_commands(settings, f"sh {shlex.quote(str(script))}")
    assert configure("--apply").returncode == 0
    command = current_hooks(settings)[0]["command"]
    switch = tmp_path / SWITCH_DIR / script.stem
    switch.parent.mkdir(parents=True)
    switch.mkdir()
    assert subprocess.run(["dash", "-c", command], timeout=10).returncode == 42
    switch.rmdir()
    switch.touch()
    assert subprocess.run(["dash", "-c", command], timeout=10).returncode == 0
    switch.unlink()
    assert subprocess.run(["dash", "-c", command], timeout=10).returncode == 42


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

    switch_dir = tmp_path / SWITCH_DIR
    switch_dir.mkdir(parents=True)
    switch = switch_dir / "push-guard"
    switch.touch()
    (switch_dir / "directory").mkdir()
    first = startup_output()
    assert first.splitlines().count(
        "WARN guard push-guard is switched OFF (~/.config/uj-guards/disabled/push-guard); "
        "remove the file to turn it back on"
    ) == 1
    assert "WARN guard directory" not in first
    assert "since the last session start" not in first
    stamp = tmp_path / ".local/state/uj-guards/last-check"
    os.utime(stamp, (1, 1))
    second = startup_output()
    assert "WARN guard push-guard was switched OFF since the last session start (" in second
    assert "since the last session start" not in startup_output()
