"""scripts/hook_switches.py and healthcheck.sh's check_hook_switches: say which hooks are switched off."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from hook_switches import SETTINGS  # noqa: E402
from hooks_fail_closed import prefix  # noqa: E402

STUBS = ('step() { :; }\nok() { echo "OK $*"; }\nwarn() { echo "WARN $*"; }\n'
         'na() { echo "NA $*"; }\nhint() { echo "HINT $*"; }\n')


@pytest.fixture
def machine(tmp_path):
    """A home and a checkout of their own, so the real switches are neither read nor touched."""
    (tmp_path / "home/.claude").mkdir(parents=True)
    (tmp_path / "repo/scripts").mkdir(parents=True)
    (tmp_path / "repo/.claude").mkdir()
    for name in ("hook_switches.py", "hooks_fail_closed.py", "upstream_guard_switches.py"):
        shutil.copy(ROOT / "scripts" / name, tmp_path / "repo/scripts" / name)
    return tmp_path


def switch(machine, name):
    folder = machine / "home/.config/uj-guards" / "disabled"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).touch()


def env_of(machine, **extra):
    base = {k: v for k, v in os.environ.items() if k not in SETTINGS.values()}
    return {**base, "HOME": str(machine / "home"), **extra}


def report(machine, **extra):
    out = subprocess.run([sys.executable, str(machine / "repo/scripts/hook_switches.py")], text=True, check=True,
                         capture_output=True, timeout=20, env=env_of(machine, **extra))
    return out.stdout.splitlines()


def health(machine):
    text = (ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    func = re.search(r"^check_hook_switches\(\) {\n.*?^}\n", text, re.S | re.M).group(0)
    script = f"set -uo pipefail\nREPO_ROOT='{machine}/repo'\n{STUBS}{func}\ncheck_hook_switches"
    return subprocess.run(["bash", "-c", script], text=True, check=True, capture_output=True, timeout=20,
                          env=env_of(machine)).stdout.splitlines()


def test_settings_match_the_documented_table():
    page = (ROOT / "docs/discipline-hooks.md").read_text(encoding="utf-8")
    assert SETTINGS == dict(re.findall(r"^\| `([a-z-]+)\.sh`.*\| `([A-Z_]+)=off` \|$", page, re.M))


def test_all_on_is_quiet(machine):
    (machine / "home/.claude/settings.json").write_text('{"env": {"SELF_CHECK": "on"}, "disableAllHooks": false}')
    assert report(machine) == []
    assert health(machine) == ["OK every hook with an off switch is on"]


def test_a_guard_switched_off_by_file_is_named(machine):
    switch(machine, "push-guard")
    assert report(machine) == ["OFF push-guard (switch file)"]


def test_an_upstream_hook_is_off_only_when_it_looks_at_its_switch(machine):
    plain = "~/.claude/hooks/scan-commit/scan-commit.sh"
    settings = machine / "home/.claude/settings.json"
    switch(machine, "scan-commit")
    for command, said in [(prefix("scan-commit", None) + plain, "OFF scan-commit (switch file)"),
                          (plain, "UNWIRED scan-commit")]:
        settings.write_text(json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": command}]}]}}))
        assert report(machine) == [said]
    assert "upstream_guard_switches.py --apply" in health(machine)[0]


def test_a_folder_or_a_dead_link_is_no_switch(machine):
    """The hooks test for a file, so calling these off would be a false alarm."""
    switch(machine, "push-guard")
    folder = machine / "home/.config/uj-guards" / "disabled"
    (folder / "delete-guard").mkdir()
    (folder / "token-guard").symlink_to(machine / "gone")
    assert report(machine) == ["OFF push-guard (switch file)"]


def test_a_misspelt_switch_file_is_not_called_off(machine):
    switch(machine, "pushguard")
    assert report(machine) == ["STRAY pushguard"]


@pytest.mark.parametrize("where", ["home/.claude/settings.json", "repo/.claude/settings.json",
                                   "repo/.claude/settings.local.json"])
def test_a_setting_counts_from_each_settings_file(machine, where):
    (machine / where).write_text(json.dumps({"env": {"ASK_GATE": "off"}}))
    assert report(machine) == [f"OFF ask-gate (ASK_GATE=off, env in {machine / where})"]


def test_the_environment_counts_and_a_hook_is_listed_once(machine):
    assert report(machine, SELF_CHECK="off") == ["OFF self-check (SELF_CHECK=off, this session's environment)"]
    (machine / "home/.claude/settings.json").write_text('{"env": {"SELF_CHECK": "off"}}')
    assert len(report(machine, SELF_CHECK="off")) == 1


def test_all_hooks_off_is_reported(machine):
    (machine / "repo/.claude/settings.local.json").write_text('{"disableAllHooks": true}')
    assert report(machine)[0].startswith("OFF every hook (disableAllHooks in ")


def test_capitals_count_only_for_the_hooks_that_accept_them(machine):
    """From each hook's own code: does it lower-case the value before comparing it with "off"?"""
    accepts = set()
    for hook, name in SETTINGS.items():
        python = hook.replace("-", "_") + ".py"
        files = [ROOT / "hooks/discipline" / f"{hook}.sh", ROOT / "hooks/discipline" / python, ROOT / "scripts" / python]
        code = "".join(p.read_text(encoding="utf-8") for p in files if p.is_file())
        if re.search(rf'"{name}"[^\n]*\.lower\(\) == "off"', code):
            accepts.add(hook)
    assert accepts and len(accepts) < len(SETTINGS)
    assert {line.split()[1] for line in report(machine, **dict.fromkeys(SETTINGS.values(), "OFF"))} == accepts


@pytest.mark.parametrize("text", ["{", "[]"])
def test_settings_it_cannot_read_are_said_so_and_the_rest_still_counts(machine, text):
    (machine / "home/.claude/settings.json").write_text(text)
    switch(machine, "delete-guard")
    assert report(machine) == ["OFF delete-guard (switch file)", f"UNREAD {machine}/home/.claude/settings.json"]


def test_health_warns_with_every_finding(machine):
    switch(machine, "push-guard")
    switch(machine, "pushguard")
    out = health(machine)
    assert out[0] == "WARN switched off: push-guard (switch file)"
    assert out[1].startswith("WARN the switch file pushguard names no guard")
    assert out[-1].startswith("HINT ")


def test_health_does_not_call_a_crash_all_on(machine):
    (machine / "repo/scripts/hook_switches.py").write_text("raise SystemExit(3)\n")
    assert [line[:4] for line in health(machine)] == ["WARN"]


def test_health_runs_the_check():
    assert re.search(r"^check_hook_switches$", (ROOT / "healthcheck.sh").read_text(encoding="utf-8"), re.M)


def test_a_hook_switched_off_in_a_neighbouring_project_is_named_with_the_project(machine):
    folder = machine / "game/.claude"
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text('{"env": {"STALL_GUARD": "off"}}')
    (folder / "settings.local.json").write_text('{"disableAllHooks": true}')
    assert report(machine) == [
        f"OFF stall-guard, in game only (STALL_GUARD=off, env in {folder / 'settings.json'})",
        f"OFF every hook, in game only (disableAllHooks in {folder / 'settings.local.json'})"]
    assert not any(line.startswith("OK") for line in health(machine))


def test_a_broken_file_in_a_neighbouring_project_does_not_hide_the_next_one(machine):
    files = {"a": "{", "a2": "[" * 100_000, "b": '{"env": {"GREP_GUARD": "off"}}', "c": '{"env": ["x"]}'}
    for name, text in files.items():
        (machine / name / ".claude").mkdir(parents=True)
        (machine / name / ".claude/settings.json").write_text(text)
    assert report(machine) == [f"UNREAD {machine / 'a/.claude/settings.json'}",
                               f"UNREAD {machine / 'a2/.claude/settings.json'}",
                               "OFF grep-guard, in b only (GREP_GUARD=off, env in "
                               f"{machine / 'b/.claude/settings.json'})"]
