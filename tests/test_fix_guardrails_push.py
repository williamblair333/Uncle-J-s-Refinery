"""q137: upstream's inline push rule goes only when a wired push-guard.sh really blocks a push to main."""
import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "scripts/fix-guardrails-push.sh"
GUARD = "bash ~/.claude/hooks/discipline/push-guard.sh"
SWITCHED = f'[ -f "$HOME/.config/uj-guards/disabled/push-guard" ] && exit 0; {GUARD}'
INLINE = "bash -c 'echo \"BLOCKED: Direct push to main/master/production\" >&2; exit 2'"
OTHER = "bash -c 'exit 0 # another rule'"


def hook(command):
    return {"type": "command", "command": command}


def entry(*commands, matcher="Bash"):
    return {"matcher": matcher, "hooks": [hook(c) for c in commands]}


def home(tmp_path, *entries, link=True):
    folder = tmp_path / ".claude/hooks/discipline"
    folder.mkdir(parents=True)
    if link:
        (folder / "push-guard.sh").symlink_to(ROOT / "hooks/discipline/push-guard.sh")
    settings = tmp_path / ".claude/settings.json"
    settings.write_text(json.dumps({"model": "x", "hooks": {"PreToolUse": list(entries)}}))
    settings.chmod(0o640)
    return settings


def run(tmp_path, *args):
    return subprocess.run(["bash", str(FIX), *args], env={**os.environ, "HOME": str(tmp_path)},
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("guard", [GUARD, SWITCHED])
def test_inline_rule_goes_when_the_guard_blocks(tmp_path, guard):
    settings = home(tmp_path, entry(INLINE), entry(OTHER), entry(guard))
    before = settings.read_text()
    assert run(tmp_path, "--check").returncode == 1
    assert settings.read_text() == before
    result = run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert json.loads(settings.read_text())["hooks"]["PreToolUse"] == [entry(OTHER), entry(guard)]
    assert json.loads(settings.read_text())["model"] == "x"
    assert settings.stat().st_mode & 0o777 == 0o640
    backups = list(settings.parent.glob("settings.json.bak.pushrule.*"))
    assert [b.read_text() for b in backups] == [before]
    after = settings.read_text()
    assert run(tmp_path).returncode == 0 and settings.read_text() == after


def test_a_neighbour_in_the_same_entry_stays(tmp_path):
    settings = home(tmp_path, entry(INLINE, OTHER), entry(GUARD))
    assert run(tmp_path).returncode == 0
    assert json.loads(settings.read_text())["hooks"]["PreToolUse"] == [entry(OTHER), entry(GUARD)]


def unwired(tmp_path):
    return home(tmp_path, entry(INLINE))


def dangling(tmp_path):
    settings = home(tmp_path, entry(INLINE), entry(GUARD), link=False)
    (settings.parent / "hooks/discipline/push-guard.sh").symlink_to(tmp_path / "gone.sh")
    return settings


def line_wrapped(tmp_path):
    return home(tmp_path, entry(INLINE), entry(GUARD.replace("bash ", "bash\n  ")))


def switched_off(tmp_path):
    settings = home(tmp_path, entry(INLINE), entry(SWITCHED))
    flag = tmp_path / ".config/uj-guards/disabled/push-guard"
    flag.parent.mkdir(parents=True)
    flag.touch()
    return settings


def syntax_error(tmp_path):
    settings = home(tmp_path, entry(INLINE), entry(GUARD), link=False)
    (settings.parent / "hooks/discipline/push-guard.sh").write_text("if then\n")
    return settings


def wrong_matcher(tmp_path):
    return home(tmp_path, entry(INLINE), entry(GUARD, matcher="Edit"))


def says_blocked_but_allows(tmp_path):
    settings = home(tmp_path, entry(INLINE), entry(GUARD), link=False)
    (settings.parent / "hooks/discipline/push-guard.sh").write_text("echo BLOCKED >&2; exit 1\n")
    return settings


def fails_open(tmp_path):
    return home(tmp_path, entry(INLINE), entry(GUARD + " || exit 1"))


def unknown_shape(tmp_path):
    return home(tmp_path, entry(INLINE), entry(GUARD + " --some-option"))


def in_background(tmp_path):
    return home(tmp_path, entry(INLINE), {"matcher": "Bash", "hooks": [{**hook(GUARD), "async": True}]})


def conditional(tmp_path):
    return home(tmp_path, entry(INLINE), {"matcher": "Bash", "hooks": [{**hook(GUARD), "if": "Bash(echo *)"}]})


@pytest.mark.parametrize("case", [unwired, dangling, line_wrapped, switched_off, syntax_error, wrong_matcher,
                                  says_blocked_but_allows, fails_open, unknown_shape, in_background, conditional])
def test_inline_rule_stays_when_the_guard_does_not_block(tmp_path, case):
    settings = case(tmp_path)
    before = settings.read_text()
    result = run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "kept" in result.stdout
    assert settings.read_text() == before


def test_a_change_made_meanwhile_is_not_lost(tmp_path):
    settings = home(tmp_path, entry(INLINE), entry(GUARD), link=False)
    (settings.parent / "hooks/discipline/push-guard.sh").write_text(
        'echo "{}" > "$HOME/.claude/settings.json"; echo BLOCKED >&2; exit 2\n')
    assert run(tmp_path).returncode == 1
    assert settings.read_text() == "{}\n"
    assert not list(settings.parent.glob("tmp*"))


def test_an_unknown_argument_changes_nothing(tmp_path):
    settings = home(tmp_path, entry(INLINE), entry(GUARD))
    before = settings.read_text()
    assert run(tmp_path, "--dry-run").returncode == 2
    assert settings.read_text() == before


def test_the_installer_runs_it_after_the_upstream_merge():
    lines = [line.strip() for line in (ROOT / "install-guardrails.sh").read_text().splitlines()]
    call = [i for i, line in enumerate(lines) if line.startswith('bash "$STACK_ROOT/scripts/fix-guardrails-push.sh" ||')]
    assert len(call) == 1 and lines.index('./install.sh "$VARIANT"') < call[0]
