"""docs/discipline-hooks.md, "Switch one off", covers every discipline hook, and names only switches that exist."""
from pathlib import Path
import re
import sys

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
    return set(re.findall(r"""environ\.get\("([A-Z_]+)"(?:, "")?\)(?:\.lower\(\))? == "off\"""", code))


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
