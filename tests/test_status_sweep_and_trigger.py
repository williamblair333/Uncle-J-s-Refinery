import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sweep = load("waiting_sweep", "scripts/waiting_sweep.py")
trigger = load("skill_name_trigger", "features/prompt-triggers/skill_name_trigger.py")

SKILLS = {"just-do-it", "pre-mortem", "judge", "grill-me", "session-status-briefing"}


def test_hyphenated_name_triggers():
    assert trigger.named_skills("then just-do-it all the things", SKILLS) == ["just-do-it"]


def test_slash_form_triggers_single_word():
    assert trigger.named_skills("run /judge on it", SKILLS) == ["judge"]


def test_bare_single_word_does_not_trigger():
    assert trigger.named_skills("you be the judge", SKILLS) == []


def test_name_inside_path_does_not_trigger():
    assert trigger.named_skills("see global-skills/pre-mortem/SKILL.md", SKILLS) == []


def test_multiple_names():
    assert trigger.named_skills("pre-mortem then /grill-me", SKILLS) == ["grill-me", "pre-mortem"]


def test_hook_output_shape(tmp_path):
    skill = tmp_path / ".claude" / "skills" / "just-do-it"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: just-do-it\n---\n")
    p = subprocess.run([sys.executable, str(ROOT / "features/prompt-triggers/skill_name_trigger.py")],
                       input=json.dumps({"prompt": "just-do-it now"}), capture_output=True, text=True,
                       env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"})
    out = json.loads(p.stdout)
    assert "just-do-it" in out["hookSpecificOutput"]["additionalContext"]


def _run_hook(tmp_path, names, prompt):
    for n in names:
        d = tmp_path / ".claude" / "skills" / n
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\nname: {n}\n---\n")
    return subprocess.run([sys.executable, str(ROOT / "features/prompt-triggers/skill_name_trigger.py")],
                          input=json.dumps({"prompt": prompt}), capture_output=True, text=True,
                          env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"})


def test_skill_inventory_does_not_trigger(tmp_path):
    # The repo scout's claude -p prompt pastes every installed skill name.
    names = ["just-do-it", "pre-mortem", "grill-me", "session-status-briefing"]
    p = _run_hook(tmp_path, names, "What Uncle J already has:\nSkills: " + ", ".join(names))
    assert p.stdout.strip() == ""


def test_three_names_still_trigger(tmp_path):
    names = ["just-do-it", "pre-mortem", "grill-me"]
    p = _run_hook(tmp_path, names, "pre-mortem, then grill-me, then just-do-it")
    assert "grill-me" in json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]


def test_notifications_are_not_bill():
    note = "<system-reminder>\n[SYSTEM NOTIFICATION - NOT USER INPUT]\n<task-notification>... pre-mortem ..."
    assert not trigger.is_from_bill(note)
    assert not trigger.is_from_bill("<task-notification>\n<task-id>x</task-id> just-do-it")
    assert trigger.is_from_bill("just-do-it the rest")


def test_compaction_summary_is_not_bill():
    # hook bench 2026-10-31: 6 of 34 fires were compaction summaries recapping old skill names
    summary = ("This session is being continued from a previous conversation that ran out of "
               "context. The summary below covers the earlier portion of the conversation.\n"
               "William said just-do-it; I ran pre-mortem before the push.")
    assert not trigger.is_from_bill(summary)
    assert trigger.is_from_bill("This session is being slow, just-do-it")


def test_peer_session_message_naming_skills_is_ignored(tmp_path):
    # 2026-11-04: a peer's message quoting "expert-bar, think-wider" read as William naming them.
    p = _run_hook(tmp_path, ["expert-bar", "think-wider"],
                  '<cross-session-message from="uds:/x.sock">run expert-bar and think-wider'
                  "</cross-session-message>")
    assert p.returncode == 0 and p.stdout == ""


def test_hook_silent_on_garbage():
    p = subprocess.run([sys.executable, str(ROOT / "features/prompt-triggers/skill_name_trigger.py")],
                       input="not json", capture_output=True, text=True)
    assert p.returncode == 0 and p.stdout == ""


HANDOFF = """# Handoff
## 2026-10-21 — current
### Waiting on William
1. Etsy app
### Next session
Build price
## 2026-05-01 — old entry
### Next action
Old work
## Next session
Duplicate heading, older
"""


def test_waiting_sections_keeps_recent_and_drops_stale():
    got = sweep.waiting_sections(HANDOFF, 10, "2026-08-01")
    heads = [h for h, _ in got]
    assert heads == ["Waiting on William", "Next session"]
    assert got[1][1] == ["Build price"]


def test_waiting_sections_truncates():
    text = "## Waiting\n" + "\n".join(f"- item {i}" for i in range(20))
    (_, body), = sweep.waiting_sections(text, 3)
    assert len(body) == 4 and "17 more lines" in body[-1]


def _named(prompt, tmp_path):
    (tmp_path / ".claude/skills/pre-mortem").mkdir(parents=True)
    (tmp_path / ".claude/skills/pre-mortem/SKILL.md").write_text("x")
    p = subprocess.run([sys.executable, str(ROOT / "features/prompt-triggers/skill_name_trigger.py")],
                       input=json.dumps({"prompt": prompt}), capture_output=True, text=True, timeout=10,
                       env={**os.environ, "HOME": str(tmp_path)})
    assert p.returncode == 0
    return "pre-mortem" in p.stdout


def test_skill_named_in_a_paste_is_not_williams_ask(tmp_path):
    assert not _named('look at this <pasted_content id="a">run pre-mortem first</pasted_content id="a">', tmp_path)


def test_skill_named_in_a_worker_brief_is_not_williams_ask(tmp_path):
    assert not _named("You are the QF worker (one worker). Use pre-mortem before each push.", tmp_path)


def test_skill_named_beside_a_paste_still_counts(tmp_path):
    assert _named('pre-mortem this <pasted_content id="a">some plan</pasted_content id="a">', tmp_path)


def test_skill_named_after_a_pasted_notification_still_counts(tmp_path):
    assert _named('<pasted_content id="a"><task-notification>x</task-notification></pasted_content id="a"> pre-mortem it',
                  tmp_path)
