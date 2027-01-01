"""refinery-doctor's jcodemunch-sessionstart check.

jcodemunch's `hook-sessionstart` injects "restored" state after a compaction or resume from one journal that all
sessions on the host share, so it mostly showed another session's searches. The doctor takes that entry out.

Everything runs against a temp HOME. No writes to the real ~/.claude.
"""

import json
import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCTOR = REPO_ROOT / "scripts" / "refinery-doctor.sh"
CHECK = "jcodemunch-sessionstart"
EXE = "'/opt/x/.venv/bin/jcodemunch-mcp'"


def run_doctor(home: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(DOCTOR), "--check", CHECK, *args],
        capture_output=True, text=True, timeout=60,
        env={**os.environ, "HOME": str(home)},
    )


def write_settings(tmp_path: Path, hooks: dict) -> Path:
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    settings = {"model": "keep-me", "hooks": hooks}
    (home / ".claude" / "settings.json").write_text(json.dumps(settings, indent=2))
    return home


def settings_of(home: Path) -> dict:
    return json.loads((home / ".claude" / "settings.json").read_text())


OTHER = {"type": "command", "command": "/x/product-md-check.sh"}
RESTORE = {"type": "command", "command": f"{EXE} hook-sessionstart"}
PRECOMPACT = [{"matcher": "", "hooks": [{"type": "command", "command": f"{EXE} hook-precompact"}]}]
WITH_RESTORE = {"PreCompact": PRECOMPACT,
                "SessionStart": [{"hooks": [OTHER]}, {"matcher": "compact|resume|fork", "hooks": [RESTORE]}]}


def test_entry_is_reported_and_dry_run_writes_nothing(tmp_path):
    home = write_settings(tmp_path, WITH_RESTORE)
    before = (home / ".claude" / "settings.json").read_bytes()
    r = run_doctor(home)
    assert r.returncode == 1
    assert "MIGRATION AVAILABLE" in r.stderr
    assert (home / ".claude" / "settings.json").read_bytes() == before


def test_fix_removes_only_that_entry_and_leaves_backup(tmp_path):
    home = write_settings(tmp_path, WITH_RESTORE)
    r = run_doctor(home, "--fix")
    assert "FIXED" in r.stderr, r.stderr
    assert settings_of(home) == {"model": "keep-me", "hooks": {
        "PreCompact": PRECOMPACT, "SessionStart": [{"hooks": [OTHER]}]}}
    backup = json.loads((home / ".claude" / "settings.json.bak").read_text())
    assert backup["hooks"] == WITH_RESTORE
    again = run_doctor(home, "--fix")
    assert again.returncode == 0 and "FIXED" not in again.stderr, again.stderr


def test_fix_keeps_a_hook_in_the_same_group(tmp_path):
    home = write_settings(tmp_path, {"SessionStart": [{"matcher": "compact", "hooks": [RESTORE, OTHER]}]})
    run_doctor(home, "--fix")
    assert settings_of(home)["hooks"] == {"SessionStart": [{"matcher": "compact", "hooks": [OTHER]}]}


def test_fix_drops_an_empty_event(tmp_path):
    home = write_settings(tmp_path, {"PreCompact": PRECOMPACT, "SessionStart": [{"hooks": [RESTORE]}]})
    run_doctor(home, "--fix")
    assert settings_of(home)["hooks"] == {"PreCompact": PRECOMPACT}


def test_without_the_entry_nothing_changes(tmp_path):
    hooks = {"PreCompact": PRECOMPACT, "SessionStart": [{"hooks": [OTHER]}]}
    home = write_settings(tmp_path, hooks)
    r = run_doctor(home, "--fix")
    assert r.returncode == 0, r.stderr
    assert settings_of(home)["hooks"] == hooks


def test_missing_settings_file_is_skipped(tmp_path):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    r = run_doctor(home, "--fix")
    assert r.returncode == 0, r.stderr
    assert not (home / ".claude" / "settings.json").exists()
