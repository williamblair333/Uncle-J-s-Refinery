"""refinery-doctor's pr-check-hook check takes one leftover Stop entry out of settings.json and nothing else.

Everything runs against a temp HOME. No writes to the real ~/.claude.
"""

import json
import os
import subprocess
from pathlib import Path

DOCTOR = Path(__file__).resolve().parents[1] / "scripts" / "refinery-doctor.sh"
OLD = {"type": "command", "command": "bash ~/.claude/hooks/discipline/pr-check.sh"}
KEEP = [{"type": "command", "command": "bash ~/.claude/hooks/discipline/unpushed-warn.sh", "timeout": 8},
        {"type": "command", "command": "bash /my/own/pr-check.sh"}]


def doctor(home, *args):
    return subprocess.run(["bash", str(DOCTOR), "--check", "pr-check-hook", *args],
                          capture_output=True, text=True, timeout=60, env={**os.environ, "HOME": str(home)})


def write(home, data):
    (home / ".claude").mkdir()
    (home / ".claude/settings.json").write_text(json.dumps(data))


def read(home, name="settings.json"):
    return json.loads((home / ".claude" / name).read_text())


def test_dry_run_reports_and_writes_nothing(tmp_path):
    data = {"hooks": {"Stop": [{"hooks": [OLD]}]}}
    write(tmp_path, data)
    r = doctor(tmp_path)
    assert r.returncode == 1 and "MIGRATION AVAILABLE" in r.stderr
    assert read(tmp_path) == data


def test_fix_removes_only_that_entry_and_keeps_a_backup(tmp_path):
    data = {"model": "m", "hooks": {"Stop": [{"hooks": [KEEP[0], OLD]}, {"hooks": [OLD]}, {"hooks": [KEEP[1]]}],
                                    "SubagentStop": [{"hooks": [OLD]}]}}
    write(tmp_path, data)
    r = doctor(tmp_path, "--fix")
    assert "FIXED" in r.stderr, r.stderr
    assert read(tmp_path) == {"model": "m", "hooks": {"Stop": [{"hooks": [KEEP[0]]}, {"hooks": [KEEP[1]]}],
                                                      "SubagentStop": [{"hooks": [OLD]}]}}
    assert read(tmp_path, "settings.json.bak") == data
    again = doctor(tmp_path, "--fix")
    assert again.returncode == 0 and "FIXED" not in again.stderr


def test_a_host_without_it_is_fine(tmp_path):
    write(tmp_path, {"hooks": {"Stop": [{"hooks": KEEP}]}})
    assert doctor(tmp_path, "--fix").returncode == 0
