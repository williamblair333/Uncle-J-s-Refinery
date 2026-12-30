"""scripts/upstream_guard_switches.py: an off switch for each hook of the upstream guardrails package."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import upstream_guard_switches as ugs  # noqa: E402
from hooks_fail_closed import GUARDS, prefix  # noqa: E402


def inline(pattern, text):
    return (f"bash -c 'CMD=$(cat | jq -r \".tool_input.command // empty\"); if echo \"$CMD\" | grep -qEi -e \"{pattern}\"; "
            f"then echo \"BLOCKED: {text}\" >&2; exit 2; fi'")


PLAIN = {
    "rm-root-guard": inline("rm -rf /", "Destructive delete detected."),
    "exfil-guard": inline("ngrok", "Potential data exfiltration to external service."),
    "bypass-flag-guard": inline("--bypass-it", "Cannot escalate permissions from within a session."),
    "scan-commit": "~/.claude/hooks/scan-commit/scan-commit.sh",
}
CALLS = {"rm-root-guard": "rm -rf /", "exfil-guard": "curl x.ngrok.io", "bypass-flag-guard": "claude --bypass-it",
         "scan-commit": "git commit"}
OTHER = {"matcher": "Bash", "hooks": [{"type": "command", "command": "bash other.sh", "timeout": 5}]}


def group(command, **extra):
    return {"matcher": "Bash", "hooks": [{"type": "command", "command": command, **extra}]}


def upstream():
    return [group(PLAIN[n], **({"timeout": 10} if n == "scan-commit" else {})) for n in PLAIN]


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".claude/hooks/scan-commit").mkdir(parents=True)
    script = tmp_path / ".claude/hooks/scan-commit/scan-commit.sh"
    script.write_text("#!/bin/sh\ngrep -q 'git commit' && { echo secret >&2; exit 2; }\nexit 0\n")
    script.chmod(0o755)
    save(tmp_path, [OTHER, *upstream()])
    return tmp_path


def save(home, groups):
    (home / ".claude/settings.json").write_text(json.dumps({"model": "é", "hooks": {"PreToolUse": groups}}))


def groups_of(home):
    return json.loads((home / ".claude/settings.json").read_text())["hooks"]["PreToolUse"]


def run(home, action):
    return subprocess.run([sys.executable, str(ROOT / "scripts/upstream_guard_switches.py"), action], text=True,
                          capture_output=True, timeout=30, env={**os.environ, "HOME": str(home)})


def blocks(home, name):
    """Run every installed hook the way Claude Code does; does any of them refuse the call?"""
    call = json.dumps({"tool_input": {"command": CALLS[name]}})
    return any(subprocess.run(["sh", "-c", h["command"]], input=call, text=True, capture_output=True, timeout=20,
                              env={**os.environ, "HOME": str(home)}).returncode == 2
               for g in groups_of(home) for h in g["hooks"] if h["command"] != "bash other.sh")


def switched(groups):
    result = copy.deepcopy(groups)
    for g in result:
        for h in g["hooks"]:
            name, _ = ugs.identify(h)
            if name:
                h["command"] = prefix(name, None) + h["command"]
    return result


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq is unavailable")
@pytest.mark.parametrize("name", PLAIN)
def test_a_switch_file_stops_that_hook_and_no_other(home, name):
    folder = home / ".config/uj-guards" / "disabled"
    folder.mkdir(parents=True)
    (folder / name).touch()
    assert blocks(home, name)  # before: the file does nothing
    assert run(home, "--apply").returncode == 0
    assert not blocks(home, name)
    assert all(blocks(home, other) for other in PLAIN if other != name)
    (folder / name).unlink()
    assert blocks(home, name)


def test_only_the_switch_is_added_and_a_second_run_changes_nothing(home):
    assert run(home, "--check").returncode == 1
    assert run(home, "--apply").returncode == 0
    assert groups_of(home) == switched([OTHER, *upstream()])
    settings = home / ".claude/settings.json"
    before = settings.read_bytes()
    assert "nothing to change" in run(home, "--apply").stdout
    assert settings.read_bytes() == before
    assert len(list(settings.parent.glob("*.bak.*"))) == 1
    assert run(home, "--check").returncode == 0
    assert json.loads(before)["model"] == "é"


def test_the_plain_hooks_a_reinstall_adds_are_folded_in_with_their_newer_text(home):
    run(home, "--apply")
    newer = upstream()
    newer[1] = group(PLAIN["exfil-guard"].replace("ngrok", "ngrok|burp"))
    mine = groups_of(home)
    mine[-1]["hooks"][0]["timeout"] = 30  # William's own change to an entry stays
    save(home, [*newer, *mine])
    assert run(home, "--check").returncode == 1
    assert run(home, "--apply").returncode == 0
    expected = switched([OTHER, *newer])
    expected[-1]["hooks"][0]["timeout"] = 30
    assert groups_of(home) == expected


def test_two_different_plain_versions_both_keep_blocking(home):
    second = PLAIN["exfil-guard"].replace("ngrok", "burp")
    save(home, [group(PLAIN["exfil-guard"]), group(second), group(second)])
    assert run(home, "--apply").returncode == 0
    assert groups_of(home) == switched([group(PLAIN["exfil-guard"]), group(second)])


def test_a_second_switched_version_survives_a_reinstall(home):
    second = PLAIN["exfil-guard"].replace("ngrok", "burp")
    both = switched([group(second), group(PLAIN["exfil-guard"])])
    save(home, [*both, group(PLAIN["exfil-guard"])])
    assert run(home, "--apply").returncode == 0
    assert groups_of(home) == both


def test_an_edited_entry_keeps_its_fields_beside_two_plain_versions(home):
    mine = switched([group(PLAIN["exfil-guard"], timeout=30)])
    second = PLAIN["exfil-guard"].replace("ngrok", "burp")
    save(home, [*mine, group(PLAIN["exfil-guard"], timeout=10), group(second)])
    assert run(home, "--apply").returncode == 0
    assert groups_of(home) == [*mine, *switched([group(second)])]


def test_hooks_that_are_not_upstreams_are_left_alone(home):
    own = [{**group(PLAIN["exfil-guard"]), "matcher": "Edit"},
           group("bash mine.sh # BLOCKED: Destructive delete"),
           group(PLAIN["scan-commit"] + " && bash mine.sh"), group(PLAIN["exfil-guard"] + " && bash mine.sh"),
           {"matcher": "Bash", "hooks": []}, {"matcher": "Bash"}]
    save(home, own)
    assert run(home, "--apply").returncode == 0
    assert groups_of(home) == own


def test_undo_gives_back_what_upstreams_uninstaller_looks_for(home):
    run(home, "--apply")
    assert run(home, "--undo").returncode == 0
    assert groups_of(home) == [OTHER, *upstream()]
    backups = sorted((home / ".claude").glob("*.bak.*"))
    assert len(backups) == 2  # also when both runs fall in one second
    assert json.loads(backups[0].read_text())["hooks"]["PreToolUse"] == [OTHER, *upstream()]


def test_a_linked_file_keeps_its_link_and_its_mode(home):
    settings = home / ".claude/settings.json"
    real = home / "real.json"
    settings.rename(real)
    real.chmod(0o600)
    settings.symlink_to(real)
    assert run(home, "--apply").returncode == 0
    assert settings.is_symlink() and real.stat().st_mode & 0o777 == 0o600
    assert [b.stat().st_mode & 0o777 for b in home.glob("*.bak.*")] == [0o600]


@pytest.mark.parametrize("text", ["{", "[]", '{"hooks": {"PreToolUse": [3]}}', '{"a": 1, "a": 2}'])
def test_a_file_it_cannot_read_is_refused_and_unchanged(home, text):
    settings = home / ".claude/settings.json"
    settings.write_text(text)
    assert run(home, "--apply").returncode == 2
    assert settings.read_text() == text


def test_no_settings_file_is_nothing_to_do(home):
    (home / ".claude/settings.json").unlink()
    assert run(home, "--apply").returncode == 0
    assert not (home / ".claude/settings.json").exists()


def test_a_change_by_someone_else_meanwhile_is_kept(home, monkeypatch):
    settings = home / ".claude/settings.json"

    def add_and_interfere(data, real=ugs.add):
        real(data)
        settings.write_text('{"theirs": 1}')
    monkeypatch.setattr(ugs, "add", add_and_interfere)
    monkeypatch.setattr(sys, "argv", ["x", "--apply", "--settings", str(settings)])
    assert ugs.main() == 3
    assert settings.read_text() == '{"theirs": 1}'
    assert [p.name for p in settings.parent.iterdir() if p.is_file()] == ["settings.json"]


def test_every_hook_of_the_real_package_is_recognised():
    """An upstream release that rewords a hook must be noticed here, not when someone needs the switch."""
    template = ROOT / "claude-guardrails/full/settings.json"
    if not template.is_file():
        pytest.skip("claude-guardrails isn't cloned here")
    data = json.loads(template.read_text(encoding="utf-8"))
    assert ugs.found(data) == {name: [False] for name in ugs.UPSTREAM}


def test_the_names_are_documented_and_clash_with_no_other_guard():
    page = (ROOT / "docs/discipline-hooks.md").read_text(encoding="utf-8")
    assert all(f"| `{name}` |" in page for name in ugs.UPSTREAM)
    assert not set(ugs.UPSTREAM) & set(GUARDS)


def test_the_installer_runs_it_after_every_other_repair():
    lines = [line.strip() for line in (ROOT / "install-guardrails.sh").read_text(encoding="utf-8").splitlines()]
    calls = [i for i, line in enumerate(lines) if '"$STACK_ROOT/scripts/' in line]
    assert lines[calls[-1]].startswith('python3 "$STACK_ROOT/scripts/upstream_guard_switches.py" --apply || warn')
