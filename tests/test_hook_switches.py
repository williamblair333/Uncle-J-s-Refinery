"""docs/discipline-hooks.md, "Switch one off", covers every discipline hook, and names only switches that exist."""
from pathlib import Path
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from hooks_fail_closed import GUARDS  # noqa: E402

PAGE = (ROOT / "docs/discipline-hooks.md").read_text(encoding="utf-8")
SECTION = PAGE.split("### Switch one off\n")[1].split("\n### ")[0]
SETTINGS, REST = SECTION.split("**A file,")
FILES, NONE = REST.split("**No switch.**")
HOOKS = {p.stem for p in (ROOT / "hooks/discipline").glob("*.sh")}
BY_SETTING = dict(re.findall(r"^\| `([a-z-]+)\.sh`.*\| `([A-Z_]+)=off` \|$", SETTINGS, re.M))
BY_FILE = set(re.findall(r"`([a-z-]+)`", FILES.split("Names:")[1]))
WITHOUT = set(re.findall(r"`([a-z-]+)\.sh`", NONE))


def code_of(hook):
    """The hook, and the Python file of the same name it calls (beside it or in scripts/)."""
    python = hook.replace("-", "_") + ".py"
    files = [ROOT / "hooks/discipline" / f"{hook}.sh", ROOT / "hooks/discipline" / python, ROOT / "scripts" / python]
    return "".join(p.read_text(encoding="utf-8") for p in files if p.is_file())


def switch_in(code):
    shell = set(re.findall(r"""^\[\[ "\$\{([A-Z_]+):-\}" == "off" \]\] && exit 0""", code, re.M))
    return shell | set(re.findall(r"""environ\.get\("([A-Z_]+)"(?:, "")?\)(?:\.lower\(\))? == "off\"""", code))


def test_every_hook_is_listed_once():
    listed = [*BY_SETTING, *(BY_FILE & HOOKS), *WITHOUT]
    assert sorted(listed) == sorted(HOOKS)


def test_each_setting_is_the_one_the_code_reads():
    assert BY_SETTING and {hook: switch_in(code_of(hook)) for hook in BY_SETTING} == {
        hook: {name} for hook, name in BY_SETTING.items()}


def test_guard_names_are_the_ones_the_installer_wires():
    assert BY_FILE == set(GUARDS)


def test_hooks_listed_without_a_switch_have_none():
    assert not {hook: found for hook in WITHOUT if (found := switch_in(code_of(hook)))}


SHELL = sorted(h for h in BY_SETTING if f'"${{{BY_SETTING[h]}:-}}"' in
               (ROOT / f"hooks/discipline/{h}.sh").read_text(encoding="utf-8"))


@pytest.mark.parametrize("hook", SHELL)
def test_a_shell_switch_is_the_first_thing_the_hook_does(hook):
    lines = (ROOT / f"hooks/discipline/{hook}.sh").read_text(encoding="utf-8").splitlines()
    assert next(x for x in lines if not x.startswith("#")).startswith(f'[[ "${{{BY_SETTING[hook]}:-}}" == "off" ]]')


@pytest.mark.parametrize("hook,tool,given", [
    ("stall-guard", "Bash", {"command": "pkill -f some-worker; echo some-worker"}),
    ("offload-check", "Agent", {"subagent_type": "general-purpose", "prompt": "do it"}),
])
def test_off_stops_a_refusal_and_any_other_value_does_not(tmp_path, hook, tool, given):
    def acts(value):
        env = {**os.environ, "HOME": str(tmp_path), "UJ_HOOK_LOG": str(tmp_path / "log"), BY_SETTING[hook]: value}
        done = subprocess.run(["bash", str(ROOT / f"hooks/discipline/{hook}.sh")], env=env, text=True, timeout=20,
                              input=json.dumps({"tool_name": tool, "tool_input": given, "session_id": "s"}),
                              capture_output=True)
        return done.returncode == 2 or '"deny"' in done.stdout
    assert acts("") and acts("on")
    assert not acts("off")


def test_off_silences_the_work_budget_whose_setting_is_also_a_number(tmp_path):
    def reminders(value):
        env = {**os.environ, "HOME": str(tmp_path / value), "SELF_WORK_BUDGET": value}
        call = json.dumps({"tool_name": "Bash", "tool_input": {"command": "true"}, "session_id": "s", "cwd": "/"})
        runs = [subprocess.run(["bash", str(ROOT / "hooks/discipline/self-work-budget.sh")], env=env, text=True,
                               timeout=20, input=call, capture_output=True).stdout for _ in range(4)]
        return sum(bool(out.strip()) for out in runs)
    assert reminders("2") > 0
    assert reminders("off") == 0
