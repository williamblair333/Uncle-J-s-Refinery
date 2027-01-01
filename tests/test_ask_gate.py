"""scripts/ask_gate.py: a turn that ends asking permission for agreed work gets one forced retry."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
SCRIPT = REPO / "scripts" / "ask_gate.py"
HOOK = REPO / "hooks" / "discipline" / "ask-gate.sh"
_spec = importlib.util.spec_from_file_location("ask_gate", SCRIPT)
ag = importlib.util.module_from_spec(_spec)
sys.path.insert(0, str(REPO / "scripts"))
_spec.loader.exec_module(ag)

# Real turn endings from transcripts. The first is the mtw2 turn William complained about, 2026-11-06.
ASKS = [
    "It would also help `forced-events`, one of the phase's open standards. Want me to look into "
    "it while the live run plays?",
    "Want me to find where the generator emits this pattern and fix it across the decks?",
    "Shall I start with the FW2/FW3 scorers?",
    "Should I do both?",
    "Do you want me to keep it going while I fix the false move reports?",
    "Would you like me to run it now?",
    "Tests pass.\n\nWant me to do that as a PR?",
    "I can add the bench too. Let me know if you'd like that.",
    "The next step is the bench. Say the word and I'll start.",
    "If you want, I can write the test.",
    # Refinery 2026-12-20: asked William to confirm the reply's own pick; he answered "follow your
    # recommendations... didn't I tell you that already".
    "**Questions for you:**\n"
    "1. Code maps: run the test first and decide after (my pick), or lean rebuild vs. use?\n"
    "2. Router: is logging pass/fail on each delegated answer the right first step?",
    "I recommend the replay bench first. Does that sequence work for you?",
    "My recommendation is option B. Agree?",
]
# William's to decide, or no ask at all.
QUIET = [
    "Should I merge PR #38 now, or wait until you've printed the coupons?",
    "Want me to push it?",
    "Shall I delete the old index?",
    "Should I post the reply?",
    "Want me to order the boards?",
    "Fixed it. The bench passes on all 12 saves.",
    "Why did the Pope die on turn 30?",
    "Which one do you mean, the wife offer or the suitor offer?",
    # a quoted ask is a mention, not this turn's ask
    'The session ended with "Want me to look into it?"',
    "Bench is green.\n\n```\nWant me to retry?\n```",
    # an earlier sentence asked, but the turn went on and did the work
    "Want me to fix it? Doing it now since it's cheap. Fixed, tests pass.",
    # a recommendation that needs William's outward-facing OK still passes
    "My recommendation is to merge #41 first. OK to merge it?",
    # a recommendation stated as a plain sentence, no question
    "My pick is the replay bench; starting it now.",
    # a question with no recommendation of mine in it is about what he wants
    "Which one do you mean, the wife offer or the suitor offer?",
]


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(ag, "LOG", tmp_path / "ask-gate.jsonl")
    monkeypatch.delenv("ASK_GATE", raising=False)
    monkeypatch.delenv("ASK_GATE_LOG", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")


@pytest.mark.parametrize("text", ASKS)
def test_permission_asks_block(text):
    v = ag.decide({"last_assistant_message": text})
    assert v and v["decision"] == "block"


@pytest.mark.parametrize("text", QUIET)
def test_real_decisions_and_plain_replies_pass(text):
    assert ag.decide({"last_assistant_message": text}) is None


def test_reason_quotes_the_ask_and_keeps_the_way_out():
    r = ag.decide({"last_assistant_message": ASKS[1]})["reason"]
    assert "find where the generator" in r
    assert "start it now" in r and "William's call" in r and "better way" in r
    assert "analysis, a draft or a review" in r   # "analyze X" must not turn into building X


def test_a_blockquote_does_not_hide_the_ask_below_it():
    assert ag.final_ask("> quoted line\nmore text.\n\nWant me to run the bench?")


# Referee (Gemini) findings on b012ac8, each reproduced here before the fix.
@pytest.mark.parametrize("text", [
    "Want me to run `git push`?",
    'Should I run "git reset --hard"?',
    "Tests pass. Want me to run `rm -rf build && git push origin main`?",
])
def test_an_outward_command_in_backticks_still_passes(text):
    assert ag.decide({"last_assistant_message": text}) is None


def test_backticked_harmless_ask_still_blocks():
    assert ag.decide({"last_assistant_message": "Want me to run `just test`?"})


def test_a_word_in_an_earlier_sentence_does_not_exempt_the_ask():
    assert ag.decide({"last_assistant_message": "I fixed the push bug. Want me to run the bench?"})


@pytest.mark.parametrize("bad", [123, ["x"], {"a": 1}, True])
def test_a_non_string_message_never_crashes(bad):
    assert ag.decide({"last_assistant_message": bad}) is None


@pytest.mark.parametrize("text", [
    "Want me to look into it\nwhile the live run plays?",
    "Done\nWant me to run the bench?",
    "All green.\n\nShould I start\non the next item?",
])
def test_an_ask_wrapped_over_lines_still_blocks(text):
    assert ag.decide({"last_assistant_message": text})


def test_blocks_only_once():
    assert ag.decide({"last_assistant_message": ASKS[1], "stop_hook_active": True}) is None


def test_kill_switch_and_headless(monkeypatch):
    monkeypatch.setenv("ASK_GATE", "off")
    assert ag.decide({"last_assistant_message": ASKS[1]}) is None
    monkeypatch.delenv("ASK_GATE")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "sdk-cli")
    assert ag.decide({"last_assistant_message": ASKS[1]}) is None


def test_reads_the_transcript_when_the_hook_has_no_message(tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_text("\n".join(json.dumps(e) for e in [
        {"type": "user", "message": {"content": "go"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": ASKS[1]}]}},
    ]) + "\n")
    assert ag.decide({"transcript_path": str(t)})


def test_replay_counts_asks_and_the_replies_they_got(tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_text("\n".join(json.dumps(e) for e in [
        {"type": "user", "message": {"content": "look at this"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": ASKS[1]}]}},
        {"type": "user", "message": {"content": "yes"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": ASKS[2]}]}},
        {"type": "user", "message": {"content": "no, not that"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Done."}]}},
        {"type": "user", "message": {"content": "thanks"}},
    ]) + "\n")
    r = ag.replay([t])
    assert (r["turn_ends"], r["fired"], r["replied_yes"], r["replied_no"]) == (3, 2, 1, 1)


def test_hook_script_blocks_and_fails_open(tmp_path):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "CLAUDE_CODE_ENTRYPOINT": "cli",
           "ASK_GATE_LOG": str(tmp_path / "log.jsonl")}
    r = subprocess.run(["bash", str(HOOK)], input=json.dumps({"last_assistant_message": ASKS[1]}),
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0 and json.loads(r.stdout)["decision"] == "block"
    logged = (tmp_path / "log.jsonl").read_text()
    assert "generator" not in logged          # counts only, no reply text
    r = subprocess.run(["bash", str(HOOK)], input="not json", capture_output=True, text=True, env=env)
    assert r.returncode == 0 and r.stdout == ""


# --- a reply that says nothing is due, 2027-01-01 ---------------------------------------------------------------
TODAY = ag.datetime.date(2027, 1, 1)
STANDARDS = """# Bar
```yaml
phase: x
standards:
  - id: one
    bar: a
    status: partial
    evidence: b
  - id: two
    status: done
  - id: three
    status: open
ideas:
  - id: four
    status: open
```
"""
IDLE_REPLIES = [
    "Quiet: no new mail, no open Refinery PR, the watch is running, and nothing is due that doesn't need William.",
    "Nothing is due without you.",
    "All quiet.",
    "The mail watch is active until about 13:56, and nothing else is due without William.",
    "Nothing new, the monitor is armed, and nothing is left to do without you until after the 01:30 run.",
    "I have nothing left to do here.",
]
NOT_IDLE = [
    "Nothing for you to do.",
    "You have nothing new to do, William.",
    "Nothing is waiting for you right now.",
    "Quiet hours still win.",
    "The Monitor expired after 30 quiet minutes; re-armed with the same filter.",
    "The note said \"nothing is due\", and that was wrong.",
]


def _repo(tmp_path, ledger):
    (tmp_path / ".git").mkdir()
    (tmp_path / "state").mkdir()
    (tmp_path / "STANDARDS.md").write_text(STANDARDS)
    if ledger is not None:
        (tmp_path / "state" / "open-work.json").write_text(ledger if isinstance(ledger, str) else json.dumps(ledger))
    return str(tmp_path)


def _entry(waits="event", why="needs an installer PR", checked="2026-12-30"):
    return {"waits_for": waits, "why": why, "checked": checked}


@pytest.mark.parametrize("text", IDLE_REPLIES)
def test_an_idle_reply_is_refused_while_open_work_has_no_entry(tmp_path, text):
    reason = ag.idle_claim(text, _repo(tmp_path, {}), TODAY)
    assert "- one: no entry" in reason and "- three: no entry" in reason
    assert "two" not in reason and "four" not in reason


@pytest.mark.parametrize("text", NOT_IDLE)
def test_other_replies_pass(tmp_path, text):
    assert ag.idle_claim(text, _repo(tmp_path, {}), TODAY) is None


def test_a_current_ledger_backs_the_idle_reply(tmp_path):
    cwd = _repo(tmp_path, {"one": _entry(), "three": _entry("2027-01-25")})
    assert ag.idle_claim("Nothing is due.", cwd, TODAY) is None


@pytest.mark.parametrize("entry,why", [
    (_entry(checked="2026-12-28"), "last checked 2026-12-28"),
    (_entry(checked="2027-01-02"), "last checked 2027-01-02"),
    (_entry(checked=None), "no date"),
    (_entry(why=" "), "no reason"),
    (_entry("2027-01-01"), "its date, 2027-01-01, has come"),
    (_entry("nobody"), "can be done now"),
])
def test_an_entry_that_excuses_nothing(tmp_path, entry, why):
    reason = ag.idle_claim("Nothing is due.", _repo(tmp_path, {"one": entry, "three": _entry()}), TODAY)
    assert f"- one: {why}" in reason and "- three:" not in reason


def test_a_broken_ledger_is_no_excuse_and_no_ledger_is_no_rule(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert ag.idle_claim("Nothing is due.", _repo(tmp_path / "a", "{"), TODAY)
    assert ag.idle_claim("Nothing is due.", _repo(tmp_path / "b", None), TODAY) is None


def test_the_hook_blocks_an_idle_reply_once_also_from_a_subfolder(tmp_path, monkeypatch):
    monkeypatch.delenv("ASK_GATE", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    hook = {"cwd": _repo(tmp_path, {}) + "/state", "last_assistant_message": "Nothing is due."}
    assert ag.decide(hook)["decision"] == "block"
    assert ag.decide({**hook, "stop_hook_active": True}) is None


def test_the_plain_reader_agrees_with_the_yaml_one_on_this_repo():
    yaml = pytest.importorskip("yaml")
    text = (REPO / "STANDARDS.md").read_text()
    block = text.split("```yaml\n", 1)[1].split("\n```", 1)[0]
    want = [i["id"] for i in yaml.safe_load(block)["standards"] if i["status"] in ("open", "partial")]
    assert want and ag.open_standards(text) == want
