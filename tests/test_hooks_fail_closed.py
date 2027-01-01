"""Exercise guard settings, runtime switches and startup warnings in temp dirs."""

import importlib.util
import json
import os
import re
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


def history_path(settings):
    return settings.with_name(settings.name + ".fail-closed-history.jsonl")


def history_lines(settings):
    return [json.loads(line) for line in history_path(settings).read_text().splitlines()]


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
    history = history_path(settings)
    assert history.stat().st_mode & 0o777 == 0o600
    record, applied_record, noop, applied_noop = history_lines(settings)
    assert applied_record == {"id": record["id"], "status": "applied"}
    assert applied_noop == {"id": noop["id"], "status": "applied"}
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
    ("bash", "pipe-to-shell-guard.sh", "if then\n"),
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


@pytest.mark.parametrize("prefix, guard", [
    ("bash -e", "push-guard.sh"),
    ("bash -eu --", "push-guard.sh"),
    ("sh -x", "push-guard.sh"),
    ("python3 -u", "token-guard.py"),
    ("python3 -X dev", "token-guard.py"),
    ("env A=b bash", "push-guard.sh"),
    ("env -i A=b python3", "token-guard.py"),
    ("/usr/bin/env bash", "push-guard.sh"),
])
def test_matching_skips_interpreter_flags_and_env(settings, prefix, guard):
    real = f"{prefix} {guard}"
    advisory = f"{prefix} unrelated --note {guard}"
    write_commands(settings, real, advisory)
    assert configure("--apply").returncode == 0
    first, second = current_hooks(settings)
    assert first["onFailure"] == "block"
    assert first["command"].endswith(real)
    assert second == {"command": advisory}


@pytest.mark.parametrize("command", [
    "bash push-guard.sh; bash surface-write-guard.sh",
    "bash -e push-guard.sh; bash -u surface-write-guard.sh",
    "env -i A=b bash -eu -- push-guard.sh; /usr/bin/env sh -x surface-write-guard.sh",
])
def test_two_matching_guards_are_rejected(settings, command):
    write_commands(settings, command)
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


@pytest.fixture
def hooks_module():
    spec = importlib.util.spec_from_file_location("hooks_fail_closed", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_compare_and_swap_keeps_concurrent_edit(settings, monkeypatch, hooks_module):
    concurrent = ORIGINAL.replace(b"untouched", b"concurrent")
    fsync = os.fsync

    def change_after_temp_write(fd):
        fsync(fd)
        settings.write_bytes(concurrent)

    monkeypatch.setattr(hooks_module.os, "fsync", change_after_temp_write)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--apply"])
    assert hooks_module.main() == 3
    assert settings.read_bytes() == concurrent
    pending, void = history_lines(settings)
    assert pending["status"] == "pending"
    assert void == {"id": pending["id"], "status": "void"}


def test_failed_replace_voids_pending_apply(settings, monkeypatch, hooks_module):
    def fail_replace(_temporary, path):
        assert path == settings
        pending, = history_lines(settings)
        assert pending["status"] == "pending"
        raise PermissionError("forced settings replace failure")

    monkeypatch.setattr(hooks_module.os, "replace", fail_replace)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--apply"])
    assert hooks_module.main() == 2
    assert settings.read_bytes() == ORIGINAL
    pending, void = history_lines(settings)
    assert void == {"id": pending["id"], "status": "void"}
    assert configure("--undo").returncode == 0
    assert settings.read_bytes() == ORIGINAL

    # An entry matching the recorded after state must still be left alone.
    hooks = current_hooks(settings)
    hooks[0] = pending["changes"][0]["after"]
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": hooks}]}}))
    before = settings.read_bytes()
    assert configure("--undo").returncode == 0
    assert settings.read_bytes() == before
    history_path(settings).write_text(json.dumps(pending) + "\n")
    assert configure("--undo").returncode == 0
    assert settings.read_bytes() == before


@pytest.mark.parametrize("partial", [False, True])
def test_apply_requires_opt_in_to_lower_coverage(settings, partial):
    write_commands(settings, "bash push-guard.sh", "bash surface-write-guard.sh")
    assert configure("--apply").returncode == 0
    hooks = current_hooks(settings)[:1]
    if partial:
        hooks.append({"command": "bash credential-guard.sh"})
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": hooks}]}}))
    before = settings.read_bytes()
    history_before = history_path(settings).read_bytes()
    refused = configure("--apply")
    assert refused.returncode == 4
    assert "surface-write-guard" in refused.stderr
    assert settings.read_bytes() == before
    assert history_path(settings).read_bytes() == history_before
    assert configure("--apply", "--accept-lower").returncode == 0
    pending, applied = history_lines(settings)[-2:]
    assert pending["accept_lower"] is True
    assert pending["counts"]["surface-write-guard"] == 0
    assert applied == {"id": pending["id"], "status": "applied"}
    assert (settings.read_bytes() != before) == partial
    assert "surface-write-guard: expected at least" not in configure("--check").stdout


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
        "publish-guard", "preflight-gate", "pipe-to-shell-guard",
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


def test_session_start_warns_about_switch_files(settings, tmp_path, monkeypatch):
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
    warning = (
        "WARN UJ_GUARDS_SWITCH_DIR_TEST is set in a real session: "
        "guard off switches may be read from the wrong place"
    )
    monkeypatch.delenv("UJ_GUARDS_SWITCH_DIR_TEST", raising=False)
    first = startup_output()
    assert warning not in first
    assert first.splitlines().count(
        "WARN guard push-guard is switched OFF (~/.config/uj-guards/disabled/push-guard); "
        "remove the file to turn it back on"
    ) == 1
    assert "WARN guard directory" not in first
    assert "since the last session start" not in first
    stamp = tmp_path / ".local/state/uj-guards/last-check"
    os.utime(stamp, (1, 1))
    monkeypatch.setenv("UJ_GUARDS_SWITCH_DIR_TEST", "")
    second = startup_output()
    assert warning in second.splitlines()
    assert "WARN guard push-guard was switched OFF since the last session start (" in second
    assert "since the last session start" not in startup_output()


# 2026-12-07 incident: WRAPPER nested quantifiers backtracked exponentially on dcup's real
# hook shape ("[ -f '<path>' ] || exit 0; python3 '<path>'"), and --apply on the live
# settings spun for 17 minutes. Red on that version (it times out), green on the linear one.
@pytest.mark.parametrize("pad", [12, 200, 5000])
def test_non_wrapper_test_commands_parse_fast(settings, pad):
    guard = "/opt/proj/Uncle-J-s-Refinery/features/dcup/" + "x" * pad + "/dcup_guard.py"
    dcup = f"[ -f {shlex.quote(guard)} ] || exit 0; python3 {shlex.quote(guard)}  # dcup:guard"
    plain = f"[ -f {guard} ] || exit 0; python3 {guard}"
    notify = "[ -d /opt/proj/Uncle-J-s-Refinery ] || exit 0; bash /opt/proj/Uncle-J-s-Refinery/scripts/session-notify.sh"
    entries = [{"type": "command", "command": c} for c in (dcup, plain, notify)]
    entries.append({"type": "command", "command": "bash ~/.claude/hooks/discipline/push-guard.sh"})
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": entries}]}}, indent=2))
    started = time.monotonic()
    result = configure("--settings", settings, "--apply")
    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 10
    hooks = json.loads(settings.read_text())["hooks"]["PreToolUse"][0]["hooks"]
    assert [h["command"] for h in hooks[:3]] == [dcup, plain, notify]      # non-guards untouched
    assert hooks[3]["command"].startswith(f'[ -f "$HOME/{SWITCH_DIR}/push-guard" ] && exit 0; ')


@pytest.mark.parametrize("path", ["/plain/path", "/tmp/a b/it's", "/q/'x'/y"])
def test_wrapper_regex_still_reads_shlex_quoted_paths(path):
    spec = importlib.util.spec_from_file_location("hooks_fail_closed", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.WRAPPER.match(f"[ -f {shlex.quote(path)} ] && exit 0; bash x.sh")


def test_session_start_shows_the_failing_check(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    scripts = tmp_path / "checkout/scripts"
    scripts.mkdir(parents=True)
    (tmp_path / "checkout/state").mkdir()
    for name in ("check-origin-main-regression.sh", "check-local-main-unpushed.sh",
                 "check-freeplay-session-age.sh", "uv-lock-pr.py"):
        (scripts / name).write_text("")
    startup = scripts / "session-start-autofix.sh"
    shutil.copyfile(ROOT / "scripts/session-start-autofix.sh", startup)
    # the line formats come from the real health check
    helpers = "\n".join(line for line in (ROOT / "healthcheck.sh").read_text().splitlines()
                        if re.match(r"(step|ok|warn|bad)\(\)", line))
    assert helpers.count("\n") == 3

    def shown(body):
        (tmp_path / "checkout/healthcheck.sh").write_text(helpers + "\n" + body)
        out = subprocess.check_output(["bash", str(startup)], text=True, timeout=10)
        return out.splitlines()

    fix = "printf '        fix: %s\\n' "
    failing = (f"step dreaming; bad 'last run 142h ago'; {fix} 'run the cron'; step docs; warn old; {fix} index; "
               "step 'login PATH'; ok fine; printf '\\nHEALTHCHECK: fail (1) -- dreaming-stale\\n'")
    assert shown(failing) == [
        "==> dreaming", "    X   last run 142h ago", "        fix: run the cron",
        "HEALTHCHECK: fail (1) -- dreaming-stale (warnings: 1; bash healthcheck.sh --quick shows them)"]
    assert shown("step a; ok b; printf '\\nHEALTHCHECK: ok\\n'") == ["HEALTHCHECK: ok"]
    assert shown("step a; echo 'healthcheck.sh: line 9: syntax error'") == [
        "==> a", "healthcheck.sh: line 9: syntax error"]
