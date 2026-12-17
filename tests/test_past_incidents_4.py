"""Regression checks that can also run on the historical script text."""
import json
import os
import re
import runpy
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_session_edit_guard import make_checkout, make_proc_entry, make_socket

REPO = Path(__file__).resolve().parents[1]


def _stub(bin_dir, name, body):
    bin_dir.mkdir(exist_ok=True)
    path = bin_dir / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _run(args, **kwargs):
    return subprocess.run(args, capture_output=True, text=True, timeout=30, check=True, **kwargs)


def _read(path):
    return (REPO / path).read_text(encoding="utf-8")


def _bash_function(text, name):
    return re.search(rf"^{name}\(\) {{\n.*?^}}\n", text, re.S | re.M).group(0)


def local_claude_command(justfile, invocation):
    return _run(
        ["just", "--justfile", str(justfile), "--working-directory", str(justfile.parent),
         "--dry-run", "local-claude", "check"],
        cwd=invocation,
    ).stderr.strip()


@pytest.mark.skipif(shutil.which("just") is None, reason="just not installed")
def test_local_claude_starts_in_the_invocation_directory(tmp_path):
    """HANDOFF: 2026-11-30 (b6, late) — local AI documented for a human rebuild."""
    invocation = tmp_path / "invocation folder"
    invocation.mkdir()
    command = local_claude_command(REPO / "justfile", invocation)
    assert shlex.split(command)[:3] == ["cd", str(invocation), "&&"], command


def stop_warning_sends(script_text, tmp_path):
    repo = tmp_path / "repo"
    # Use an existing commit as the baseline, with only one tracked file checked out.
    _run(["git", "clone", "--shared", "--no-checkout", str(REPO), str(repo)], cwd=tmp_path)
    changed = "tests/test_past_incidents.py"
    _run(["git", "sparse-checkout", "set", "--no-cone", f"/{changed}"], cwd=repo)
    _run(["git", "checkout", "--detach", "HEAD"], cwd=repo)
    with (repo / changed).open("a", encoding="utf-8") as f:
        f.write("\n# pending change\n")
    (repo / ".session-end.yml").write_text(
        json.dumps({"trigger": {"file_types": [".py"]}, "mandatory": ["session-notes.md"]}),
        encoding="utf-8",
    )
    (repo / "state").mkdir()
    (repo / ".venv/bin").mkdir(parents=True)
    (repo / ".venv/bin/python3").symlink_to(sys.executable)
    script = repo / "session-end-check.sh"
    script.write_text(script_text, encoding="utf-8")
    # JSON is valid YAML. Use its stdlib decoder for this fixture so the shell
    # test can run in a venv without PyYAML while still exercising the gate.
    (repo / "yaml.py").write_text("from json import load as safe_load\n", encoding="utf-8")
    fake = tmp_path / "bin"
    calls = tmp_path / "sends"
    _stub(fake, "curl", 'printf "%s\\n" "$*" >> "$SEND_LOG"\ncat >/dev/null\n')
    _stub(fake, "date", "echo 1700000000\n")  # Both stops are within the same 15-second window.
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "SEND_LOG": str(calls),
           "PYTHONPATH": str(repo), "TELEGRAM_BOT_TOKEN": "123:test", "TELEGRAM_CHAT_ID": "456"}
    for _ in range(2):
        _run(["bash", str(script), "--stop-hook"], cwd=repo, env=env, input="")
    return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []


def test_stop_hook_deduplicates_identical_telegram_warnings(tmp_path):
    """HANDOFF: What happened (2026-05-15 → 2026-05-20)."""
    sends = stop_warning_sends(_read("scripts/session-end-check.sh"), tmp_path)
    assert len(sends) == 1, sends
    assert "stale mandatory docs: session-notes.md" in sends[0]


def scratchpad_edit_decision(script_path, tmp_path):
    guard = runpy.run_path(str(script_path))
    # The session works in a git checkout and writes to its own scratchpad outside any checkout,
    # while another live session sits in a different non-git directory. Same root (None) for
    # both non-git paths must not read as "another session owns this checkout".
    checkout = make_checkout(tmp_path / "a/repo")
    scratch = tmp_path / "a/scratch"
    other = tmp_path / "b/scratch"
    for directory in (scratch, other):
        directory.mkdir(parents=True)
    proc, sockets = tmp_path / "proc", tmp_path / "sockets"
    make_proc_entry(proc, 10, cwd=checkout)
    make_proc_entry(proc, 100, parent_pid=10, cmdline=b"python3\0", cwd=checkout)
    make_proc_entry(proc, 20, cwd=other)
    for pid in (10, 20):
        make_socket(sockets, pid)
    data = {"cwd": str(checkout), "tool_input": {"file_path": str(scratch / "notes.md")}}
    return guard["decide"](data, sockets, proc, 100)


def test_session_can_edit_its_own_non_git_scratchpad(tmp_path):
    """HANDOFF: 2026-11-30 — delegate crash found; agy runs tests in other jails."""
    reason = scratchpad_edit_decision(REPO / "scripts/session_edit_guard.py", tmp_path)
    assert reason is None, reason


def gateway_poll_offset(script_text, tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "lib").symlink_to(REPO / "scripts/lib", target_is_directory=True)
    script = scripts / "telegram-gateway-poll.sh"
    script.write_text(script_text, encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    # Non-text updates still advance the offset and never send a reply or launch Claude.
    response = tmp_path / "getUpdates.json"
    response.write_text(json.dumps({"ok": True, "result": [
        {"update_id": 41, "message": {"message_id": 1, "chat": {"id": 456}, "sticker": {"emoji": "👍"}}},
        {"update_id": 42, "message": {"message_id": 2, "chat": {"id": 456}, "sticker": {"emoji": "👋"}}},
    ]}), encoding="utf-8")
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=123:test\nTELEGRAM_CHAT_ID=456\n", encoding="utf-8")
    fake = tmp_path / "bin"
    _stub(fake, "curl", 'case "$*" in\n'
          '  *getUpdates*) cat "$POLL_RESPONSE";;\n'
          '  *"-K -"*) case "$(cat)" in *getUpdates*) cat "$POLL_RESPONSE";; *) exit 1;; esac;;\n'
          '  *) exit 1;;\nesac\nprintf "\\n200"\n')
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
           "POLL_RESPONSE": str(response), "QF_TELEGRAM_GATEWAY_POLL_ROOT": str(tmp_path)}
    _run(["bash", str(script)], cwd=tmp_path, env=env, input="")
    log = (state / "telegram-gateway.log").read_text(encoding="utf-8")
    return int(re.findall(r"Offset updated to (\d+)", log)[-1]), log


def test_telegram_gateway_parses_polled_updates(tmp_path):
    """HANDOFF: 2026-05-20 (session 5)."""
    offset, log = gateway_poll_offset(_read("scripts/telegram-gateway-poll.sh"), tmp_path)
    assert offset == 43, log


WINDOWS_JOBS = (
    "uncle-j-auto-maintain", "uncle-j-healthcheck-notify", "uncle-j-jcodemunch-reindex",
    "uncle-j-jdocmunch-reindex", "uncle-j-memweave-sync", "uncle-j-session-stats",
    "uncle-j-dreaming",
)


def test_dreaming_cron_missing_by_state():
    src = _read("healthcheck.sh")
    jobs = "\n".join(job for job in WINDOWS_JOBS if job != "uncle-j-dreaming")
    script = """PLATFORM=linux
feature_disabled() { return 1; }
dreaming_state() { echo "$state"; }
scheduled_jobs() { crontab -l; }
crontab() { echo "$jobs"; }
"""
    script += "".join(f'{name}() {{ echo "{name.upper()}: $*"; }}\n'
                      for name in ("step", "ok", "bad", "warn", "na", "hint", "record_fail"))
    script += _bash_function(src, "check_crons") + "check_crons\n"

    def check(state):
        return _run(["bash", "-c", script], env={**os.environ, "state": state, "jobs": jobs}).stdout

    out = check("on")
    assert "BAD: job missing: uncle-j-dreaming" in out
    assert "RECORD_FAIL: cron-missing(uncle-j-dreaming)" in out
    out = check("not-set-up")
    assert "job missing:" not in out
    assert "NA: job: uncle-j-dreaming (dreaming not set up on this host)" in out
    assert "HINT: dreaming not set up on this host (features/dreaming/install.sh)" in out
    assert "uncle-j-dreaming" not in check("off")


def windows_cron_check(health_text, tmp_path):
    fake = tmp_path / "bin"
    calls = tmp_path / "scheduler-calls"
    jobs = tmp_path / "tasks.txt"
    jobs.write_text("".join(f"TaskName: \\{job}\nStatus: Ready\n\n" for job in WINDOWS_JOBS),
                    encoding="utf-8")
    _stub(fake, "schtasks", 'echo schtasks >> "$SCHEDULER_CALLS"\ncat "$TASK_LIST"\n')
    _stub(fake, "crontab", 'echo crontab >> "$SCHEDULER_CALLS"\nexit 1\n')
    stubs = "".join(f'{name}() {{ echo "{name.upper()}: $*"; }}\n'
                    for name in ("step", "ok", "bad", "warn", "hint", "record_fail"))
    scheduled = _bash_function(health_text, "scheduled_jobs") if "scheduled_jobs()" in health_text else ""
    script = ("set -o pipefail\nPLATFORM=windows\nREPO_ROOT=/r\nfeature_disabled() { return 1; }\n"
              + "dreaming_state() { echo on; }\n"
              + stubs + scheduled + _bash_function(health_text, "check_crons") + "check_crons\n")
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
           "SCHEDULER_CALLS": str(calls), "TASK_LIST": str(jobs)}
    out = _run(["bash", "-c", script], env=env).stdout
    return out, calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []


def test_windows_healthcheck_finds_jobs_without_using_crontab(tmp_path):
    """HANDOFF: 2026-07-30 (session 2) — fix(platform): close the port's silent-failure gaps."""
    out, calls = windows_cron_check(_read("healthcheck.sh"), tmp_path)
    assert "BAD:" not in out and "RECORD_FAIL:" not in out, (out, calls)
    assert calls == ["schtasks"], calls
    assert {line.split()[-1] for line in out.splitlines() if line.startswith("OK: ")} == set(WINDOWS_JOBS)
