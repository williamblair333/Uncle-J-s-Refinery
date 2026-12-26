"""scripts/check_permission_rules.py and healthcheck.sh's check_permission_rules: rules that protect nothing."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STUBS = 'step() { :; }\nok() { echo "OK $*"; }\nwarn() { echo "WARN $*"; }\nhint() { echo "HINT $*"; }\n'


@pytest.fixture
def machine(tmp_path):
    """A home and a checkout of their own, so the real settings aren't read."""
    (tmp_path / "home/.claude").mkdir(parents=True)
    (tmp_path / "repo/scripts").mkdir(parents=True)
    (tmp_path / "repo/.claude").mkdir()
    shutil.copy(ROOT / "scripts/check_permission_rules.py", tmp_path / "repo/scripts")
    return tmp_path


def rules(machine, where="home/.claude/settings.json", **lists):
    (machine / where).write_text(json.dumps({"permissions": lists}))


def report(machine):
    return subprocess.run([sys.executable, str(machine / "repo/scripts/check_permission_rules.py")], text=True, check=True,
                          capture_output=True, timeout=20,
                          env={**os.environ, "HOME": str(machine / "home")}).stdout.splitlines()


def health(machine):
    text = (ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    func = re.search(r"^check_permission_rules\(\) {\n.*?^}\n", text, re.S | re.M).group(0)
    script = f"set -uo pipefail\nREPO_ROOT='{machine}/repo'\n{STUBS}{func}\ncheck_permission_rules"
    return subprocess.run(["bash", "-c", script], text=True, check=True, capture_output=True, timeout=20,
                          env={**os.environ, "HOME": str(machine / "home")}).stdout.splitlines()


@pytest.mark.parametrize("rule", [
    "Edit ~/.bashrc", "Bash rm -rf *", "Read:~/.ssh/**",  # the form they had until 2026-06-06
    "Read(~/.ssh/**","read(~/x)", "~/.ssh/**", "", 7, None,
])
def test_a_rule_that_protects_nothing_is_named(machine, rule):
    rules(machine, deny=["Read(~/.aws/**)", rule])
    out = report(machine)
    assert out[0] == "RULES 2" and len(out) == 2
    assert out[1].startswith(f"BAD deny {json.dumps(rule)} (")


@pytest.mark.parametrize("rule", [
    "Bash", "Bash(*)", "Bash(rm -rf *)", "Bash(sudo *)", "Edit(~/.bashrc)", "Read(**/.env)", "Read(//etc/**)",
    "Read(~/Library/Application Support/Electrum/**)", "WebFetch(domain:example.com)", "Bash(echo (x))",
    "mcp__puppeteer", "mcp__claude_ai_Gmail__send_message", "mcp__plugin-x__get_*", "*",
])
def test_a_rule_the_docs_allow_passes(machine, rule):
    rules(machine, deny=[rule], ask=[rule])
    assert report(machine) == ["RULES 2"]


@pytest.mark.parametrize("where", ["home/.claude/settings.json", "repo/.claude/settings.json",
                                   "repo/.claude/settings.local.json"])
def test_each_settings_file_and_the_ask_list_count(machine, where):
    rules(machine, where, ask=["Bash git push"])
    assert report(machine) == ["RULES 1", f'BAD ask "Bash git push" ({machine / where})']


@pytest.mark.parametrize("text", ["{", "[]", '{"permissions": []}', '{"permissions": {"deny": "Bash"}}'])
def test_settings_it_cannot_read_are_said_so(machine, text):
    (machine / "home/.claude/settings.json").write_text(text)
    assert report(machine) == ["RULES 0", f"UNREAD {machine}/home/.claude/settings.json"]


def test_no_settings_at_all_is_no_finding(machine):
    assert report(machine) == ["RULES 0"]


def test_health_warns_with_the_rule_and_is_quiet_otherwise(machine):
    rules(machine, deny=["Edit ~/.bashrc"])
    out = health(machine)
    assert out[0].startswith('WARN ignored, so it protects nothing: deny "Edit ~/.bashrc" (') and out[1].startswith("HINT ")
    rules(machine, deny=["Edit(~/.bashrc)"])
    assert health(machine) == ["OK all 1 deny and ask rules have a form Claude Code can use"]


def test_health_does_not_call_a_crash_all_well(machine):
    (machine / "repo/scripts/check_permission_rules.py").write_text("raise SystemExit(3)\n")
    assert [line[:4] for line in health(machine)] == ["WARN"]


def test_health_passes_on_anything_else_the_check_says(machine):
    script = machine / "repo/scripts/check_permission_rules.py"
    script.write_text('import sys\nprint("odd", file=sys.stderr, flush=True)\nprint("RULES 40")\n')
    assert health(machine)[0] == "WARN the permission check also said: odd"


def test_health_runs_the_check():
    assert re.search(r"^check_permission_rules$", (ROOT / "healthcheck.sh").read_text(encoding="utf-8"), re.M)
