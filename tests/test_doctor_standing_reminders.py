"""refinery-doctor's standing-reminders check: the STANDING INSTRUCTION prompt hooks stay silent on automated notices.

Everything runs against a temp HOME. No writes to the real ~/.claude.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

DOCTOR = Path(__file__).resolve().parents[1] / "scripts" / "refinery-doctor.sh"
REMINDERS = ["echo 'STANDING INSTRUCTION: Check memweave (scripts/memweave/mw_search.py) first.'",
             "echo 'STANDING INSTRUCTION: Route through the stack \u2014 jcodemunch.'"]
OTHER = {"type": "command", "command": "bash /x/other.sh"}


def doctor(home, *args):
    return subprocess.run(["bash", str(DOCTOR), "--check", "standing-reminders", *args],
                          capture_output=True, text=True, timeout=60, env={**os.environ, "HOME": str(home)})


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".claude").mkdir()
    groups = [{"hooks": [{"type": "command", "command": c}]} for c in REMINDERS] + [{"hooks": [OTHER]}]
    (tmp_path / ".claude/settings.json").write_text(json.dumps({"model": "keep-me", "hooks": {"UserPromptSubmit": groups}}))
    return tmp_path


def settings(home, name="settings.json"):
    return json.loads((home / ".claude" / name).read_text(encoding="utf-8"))


def commands(home):
    return [h["command"] for g in settings(home)["hooks"]["UserPromptSubmit"] for h in g["hooks"]]


def test_dry_run_reports_and_writes_nothing(home):
    before = (home / ".claude/settings.json").read_bytes()
    r = doctor(home)
    assert r.returncode == 1 and "MIGRATION AVAILABLE" in r.stderr
    assert (home / ".claude/settings.json").read_bytes() == before


def test_fix_changes_only_the_reminders_once_and_keeps_a_backup(home):
    original = settings(home)
    r = doctor(home, "--fix")
    assert "FIXED" in r.stderr, r.stderr
    now = commands(home)
    assert all(new.endswith(f" || {old}") for new, old in zip(now, REMINDERS))
    assert now[2] == OTHER["command"] and settings(home)["model"] == "keep-me"
    assert settings(home, "settings.json.bak") == original
    again = doctor(home, "--fix")
    assert again.returncode == 0 and "FIXED" not in again.stderr
    assert commands(home) == now


@pytest.mark.parametrize("prompt, speaks", [
    ("fix the login bug", True),
    ("QF manager heartbeat: check the mail", True),
    ('<cross-session-message from="uds:/x">please look</cross-session-message>', True),
    ("why did I get a <task-notification> here?", True),
    ('say "hello" <task-notification>', True),
    ("<task-notification>\n<task-id>b1</task-id>", False),
    ("[SYSTEM NOTIFICATION - NOT USER INPUT]\nThis is an automated event", False),
])
def test_the_reminder_speaks_for_a_request_and_not_for_a_notice(home, prompt, speaks):
    doctor(home, "--fix")
    for separators in ((",", ":"), (", ", ": ")):
        payload = json.dumps({"session_id": "s", "cwd": "/p", "prompt": prompt}, separators=separators)
        for command, old in zip(commands(home), REMINDERS):
            r = subprocess.run(["sh", "-c", command], input=payload, capture_output=True, text=True, timeout=10)
            assert r.returncode == 0
            assert r.stdout == (old.removeprefix("echo '").removesuffix("'") + "\n" if speaks else "")


def test_a_host_without_reminders_is_fine(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_text('{"hooks": {}}')
    assert doctor(tmp_path, "--fix").returncode == 0
