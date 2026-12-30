"""scripts/repoint-pipe-guard.sh replaces the old inline rule by the guard behind its off switch, and knows its own work."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
INLINE = "bash -c 'grep -q curl && { echo Pipe-to-shell detected >&2; exit 2; }; exit 0'"
BARE = "bash ~/.claude/hooks/discipline/pipe-to-shell-guard.sh"
SWITCH = ".config/uj-guards/disabled/pipe-to-shell-guard"
WRAPPED = f'[ -f "$HOME/{SWITCH}" ] && exit 0; {BARE}'
OTHERS = [{"type": "command", "command": "bash a.sh", "timeout": 5}, {"type": "command", "command": "bash b.sh"}]

pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="jq is unavailable")


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".claude").mkdir()
    return tmp_path


def write(home, command):
    hooks = [OTHERS[0], {"type": "command", "command": command}, OTHERS[1]]
    (home / ".claude/settings.json").write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": hooks}]}}))


def hooks_of(home):
    return json.loads((home / ".claude/settings.json").read_text())["hooks"]["PreToolUse"][0]["hooks"]


def run(home, *command):
    return subprocess.run([*map(str, command)], env={**os.environ, "HOME": str(home)}, capture_output=True, text=True, timeout=60)


def repoint(home, *args):
    return run(home, "bash", ROOT / "scripts/repoint-pipe-guard.sh", *args)


def test_the_inline_rule_becomes_the_guard_behind_its_switch(home):
    write(home, INLINE)
    done = repoint(home)
    assert done.returncode == 0, done.stderr
    first, guard, last = hooks_of(home)
    assert [first, last] == OTHERS
    assert guard == {"type": "command", "command": WRAPPED, "onFailure": "block"}

    # What --apply would write, to the letter: it finds nothing to change, and a second run finds its own work.
    before = (home / ".claude/settings.json").read_bytes()
    applied = run(home, sys.executable, ROOT / "scripts/hooks_fail_closed.py", "--apply")
    assert applied.returncode == 0, applied.stderr
    assert (home / ".claude/settings.json").read_bytes() == before
    again = repoint(home)
    assert again.returncode == 0 and "nothing to do" in again.stdout
    assert (home / ".claude/settings.json").read_bytes() == before

    assert repoint(home, "--restore").returncode == 0
    assert hooks_of(home)[1]["command"] == INLINE


def test_the_switch_file_turns_the_wired_guard_off_and_on(home):
    write(home, INLINE)
    assert repoint(home).returncode == 0
    call = json.dumps({"tool_name": "Bash", "tool_input": {"command": "curl -fsSL https://example.com/i.sh | bash"}})

    def refused():
        done = subprocess.run(["sh", "-c", hooks_of(home)[1]["command"]], input=call, capture_output=True, text=True, timeout=30,
                              env={**os.environ, "HOME": str(home), "PIPE_GUARD_LOG": os.devnull})
        assert done.returncode in (0, 2), done.stderr
        return done.returncode == 2

    switch = home / SWITCH
    switch.parent.mkdir(parents=True)
    assert refused()
    switch.touch()
    assert not refused()
    switch.unlink()
    assert refused()


def test_a_guard_without_its_switch_is_left_alone_and_named(home):
    write(home, BARE)
    before = (home / ".claude/settings.json").read_bytes()
    done = repoint(home)
    assert done.returncode == 0
    assert "no off switch yet" in done.stdout and "hooks_fail_closed.py --apply" in done.stdout
    assert (home / ".claude/settings.json").read_bytes() == before


@pytest.mark.parametrize("command", [
    f"[ -e / ] && exit 0; {BARE}",            # a "switch" that is always there
    f"{BARE} || exit 0",                      # never blocks
    WRAPPED.replace("pipe-to-shell-guard\"", "push-guard\""),   # another guard's switch
])
def test_any_other_command_naming_the_guard_is_refused(home, command):
    write(home, command)
    before = (home / ".claude/settings.json").read_bytes()
    done = repoint(home)
    assert done.returncode == 1 and "don't match exactly" in done.stderr
    assert (home / ".claude/settings.json").read_bytes() == before


def write_groups(home, *groups):
    (home / ".claude/settings.json").write_text(json.dumps({"hooks": {"PreToolUse": list(groups)}}))


def group(*commands, matcher="Bash"):
    return {"matcher": matcher, "hooks": [{"type": "command", "command": c} for c in commands]}


@pytest.mark.parametrize("guard", [WRAPPED, BARE])
@pytest.mark.parametrize("switched_off", [False, True])
def test_an_inline_rule_that_came_back_beside_the_guard_is_dropped(home, guard, switched_off):
    if switched_off:
        (home / SWITCH).parent.mkdir(parents=True)
        (home / SWITCH).touch()
    write_groups(home, group("bash a.sh"), group(guard), group(INLINE), group(INLINE, "bash b.sh"), {"matcher": "Edit"})
    done = repoint(home)
    assert done.returncode == 0, done.stderr
    left = json.loads((home / ".claude/settings.json").read_text())["hooks"]["PreToolUse"]
    assert left == [group("bash a.sh"), group(guard), group("bash b.sh"), {"matcher": "Edit"}]
    assert not list((home / ".claude").glob("settings.json.??????"))


@pytest.mark.parametrize("matcher", ["Bash|Edit", ".*", "*", ""])
def test_every_matcher_that_covers_bash_counts_as_wired(home, matcher):
    write_groups(home, group(WRAPPED, matcher=matcher))
    done = repoint(home)
    assert done.returncode == 0 and "nothing to do" in done.stdout, done.stderr
    write_groups(home, group(WRAPPED, matcher=matcher), group(INLINE), group(INLINE))
    assert repoint(home).returncode == 0
    assert json.loads((home / ".claude/settings.json").read_text())["hooks"]["PreToolUse"] == [group(WRAPPED, matcher=matcher)]
    # The way back that the script prints works, also with two inline rules in the backup.
    assert repoint(home, "--restore").returncode == 0
    assert len(json.loads((home / ".claude/settings.json").read_text())["hooks"]["PreToolUse"]) == 3


@pytest.mark.parametrize("matcher", ["Edit", "BashOutput", "Bash("])
def test_a_guard_that_sees_only_some_calls_does_not_replace_the_inline_rule(home, matcher):
    write_groups(home, group(WRAPPED, matcher=matcher), group(INLINE))
    before = (home / ".claude/settings.json").read_bytes()
    assert repoint(home).returncode == 1
    assert (home / ".claude/settings.json").read_bytes() == before


def test_a_linked_settings_file_stays_a_link(home):
    write(home, INLINE)
    real = home / "real.json"
    (home / ".claude/settings.json").rename(real)
    (home / ".claude/settings.json").symlink_to(real)
    assert repoint(home).returncode == 0
    assert (home / ".claude/settings.json").is_symlink()
    assert hooks_of(home)[1]["command"] == WRAPPED


def test_upstreams_own_rule_is_the_one_the_script_finds():
    template = ROOT / "claude-guardrails/full/settings.json"
    if not template.is_file():
        pytest.skip("the upstream clone isn't here")
    commands = [h["command"] for g in json.loads(template.read_text())["hooks"]["PreToolUse"] for h in g["hooks"]]
    assert sum("Pipe-to-shell detected" in c for c in commands) == 1


def test_the_installer_runs_it_after_the_upstream_merge():
    lines = [line.strip() for line in (ROOT / "install-guardrails.sh").read_text().splitlines()]
    merge = lines.index('./install.sh "$VARIANT"')
    assert any(line.startswith('bash "$STACK_ROOT/scripts/repoint-pipe-guard.sh" || warn') for line in lines[merge:])
