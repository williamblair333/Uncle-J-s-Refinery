import json
from pathlib import Path
import re
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "scripts/idempotence-gate.sh"
COMPARE = ROOT / "scripts/idempotence_compare.py"


def helper(*args, floors=False):
    # The fixtures are tiny, so the real-install coverage floors are off unless a test asks for them.
    env = None if floors else {**__import__("os").environ, "IDEMPOTENCE_MIN_FILES": "0",
                               "IDEMPOTENCE_MIN_HOOKS": "0"}
    return subprocess.run(
        [sys.executable, COMPARE, *args], capture_output=True, text=True, check=False, env=env
    )


@pytest.fixture
def snapshots(tmp_path):
    def make(name, *, files=None, settings=None, status="", cron=""):
        home = tmp_path / name / ".claude"
        snapshot = tmp_path / name / "snapshot"
        home.mkdir(parents=True)
        snapshot.mkdir()
        for relative, content in (files or {}).items():
            path = home / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        (home / "settings.json").write_text(json.dumps(settings or {}), encoding="utf-8")
        (snapshot / "git-status.txt").write_text(status, encoding="utf-8")
        (snapshot / "crontab.txt").write_text(cron, encoding="utf-8")
        result = helper("--capture", home, snapshot)
        assert result.returncode == 0, result.stderr
        return snapshot
    return make


def test_identical(snapshots):
    first = snapshots("first", files={"CLAUDE.md": "policy"})
    second = snapshots("second", files={"CLAUDE.md": "policy"})
    (second / "claude-calls.log").write_text("mcp add -s user example\n")
    result = helper(first, second)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith("COVERAGE: ") and "DIFF" not in result.stdout


def test_near_empty_snapshot_fails_the_default_floor(snapshots):
    """Two identical but almost empty snapshots mean the installers didn't run, not that they're idempotent."""
    first = snapshots("first", files={"CLAUDE.md": "policy"})
    second = snapshots("second", files={"CLAUDE.md": "policy"})
    result = helper(first, second, floors=True)
    assert result.returncode == 1
    assert "snapshot too small to prove anything" in result.stdout


def test_changed_claude_file(snapshots):
    result = helper(snapshots("first", files={"hooks/example.sh": "before"}),
                    snapshots("second", files={"hooks/example.sh": "after"}))
    assert result.returncode == 1
    assert "~/.claude/hooks/example.sh changed" in result.stdout


@pytest.mark.parametrize("second, expected", [
    ('{"run":1}\n{"run":2}\n', 0),
    ('{"run":9}\n{"run":2}\n', 1),
], ids=["append", "rewrite"])
def test_fail_closed_history(snapshots, second, expected):
    path = "settings.json.fail-closed-history.jsonl"
    result = helper(snapshots("first", files={path: '{"run":1}\n'}),
                    snapshots("second", files={path: second}))
    assert result.returncode == expected, result.stdout + result.stderr
    if expected:
        assert f"~/.claude/{path} changed" in result.stdout


def test_volatile_paths(snapshots):
    first = snapshots("first", files={"settings.json.bak": "old", "logs/trace": "first",
                                      "CLAUDE.md.bak.20261205010000": "old policy"})
    second = snapshots("second", files={"settings.json.bak": "new", "logs/trace": "second",
                                        "CLAUDE.md.bak.20261205010001": "new policy"})
    result = helper(first, second)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("second_event", ["PreToolUse", "PostToolUse"])
def test_duplicate_hook(snapshots, second_event):
    hook = {"hooks": [{"type": "command", "command": "bash example.sh"}]}
    hooks = {"PreToolUse": [hook]}
    hooks.setdefault(second_event, []).append(hook)
    settings = {"hooks": hooks}
    result = helper(snapshots("first", settings=settings), snapshots("second", settings=settings))
    assert result.returncode == 1
    assert "duplicate hook command" in result.stdout
    assert "bash example.sh" in result.stdout


def test_duplicate_crontab_line(snapshots):
    cron = "0 7 * * * bash example.sh\n" * 2
    result = helper(snapshots("first", cron=cron), snapshots("second", cron=cron))
    assert result.returncode == 1
    assert "duplicate crontab line" in result.stdout
    assert "bash example.sh" in result.stdout


def test_dirty_git_status(snapshots):
    first = snapshots("first", status=" M tracked.txt\n?? untracked.txt\n")
    second = snapshots("second", status=" M tracked.txt\n?? untracked.txt\n")
    result = helper(first, second)
    assert result.returncode == 1
    assert "run 1 git status is dirty" in result.stdout
    assert " M tracked.txt" in result.stdout
    assert "?? untracked.txt" in result.stdout


def test_settings_cron_and_hook_count_diffs(snapshots):
    hook = {"hooks": [{"type": "command", "command": "bash example.sh"}]}
    first = snapshots("first")
    second = snapshots("second", settings={"hooks": {"PreToolUse": [hook]}},
                       cron="0 7 * * * bash example.sh\n")
    result = helper(first, second)
    assert result.returncode == 1
    for section in ("settings.json", "crontab", "hook counts"):
        assert f"--- run 1/{section}\n+++ run 2/{section}" in result.stdout
    assert '+  "PreToolUse": 1' in result.stdout
    assert "+0 7 * * * bash example.sh" in result.stdout


def test_gate_bash_syntax():
    subprocess.run(["bash", "-n", GATE], check=True)


def test_gate_installers_exist():
    script = GATE.read_text(encoding="utf-8")
    features = re.search(r"feature_installers=\(\n(.*?)\n    \)", script, re.S)
    assert features
    commands = re.findall(r"^ *run_installer (?:bash )?(\./)?(install[\w-]*\.sh)\b",
                          script, re.M)
    assert {name for _, name in commands} == {"install.sh", "install-reliability.sh"}
    paths = features[1].split()
    assert set(paths) == {
        "features/dcup/install.sh",
        "features/tool-recipes/install.sh",
        "features/product-quality/install.sh",
        "features/prompt-triggers/install.sh",
        # 2026-12-06, with fake secrets and gh/journalctl/Telegram-curl shims inside the container:
        "features/dreaming/install.sh",
        "features/session-stats/install.sh",
        "features/antigravity/install.sh",
        "features/cron-catchup/install.sh",
        "features/repo-scout/install.sh",
        "features/telegram-gateway/install.sh",
        "features/auto-skill/install.sh",
        "features/skill-manager/install.sh",
        "features/telegram-notify/install.sh",
        "features/gemini-integration/install.sh",
    }
    for path in paths + [name for _, name in commands]:
        assert (ROOT / path).is_file(), path
