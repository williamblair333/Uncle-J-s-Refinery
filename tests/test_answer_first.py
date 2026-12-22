"""answer-first: after William writes mid-turn, tool calls wait for a visible reply.

The replay case is autark session 95221db9 (2026-12-21): two corrections, no answer, work carried on.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import time

import pytest

HOOKS = Path(__file__).resolve().parent.parent / "hooks" / "discipline"


def human(text="stop doing that", mid="m1"):
    return {"type": "attachment", "uuid": "u-" + mid, "attachment": {
        "type": "queued_command", "prompt": text, "source_uuid": mid, "commandMode": "prompt",
        "origin": {"kind": "human"}, "humanTurn": True}}


def peer():
    r = human("a note from another session", "p1")
    r["attachment"]["origin"] = {"kind": "peer"}
    return r


def assistant(*blocks):
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}}


def say(text="On it."):
    return {"type": "text", "text": text}


TOOL = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}
THINK = {"type": "thinking", "thinking": "I skipped the guide's steps."}
RESULT = {"type": "user", "message": {"role": "user", "content": [
    {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "ok"}]}]}}


@pytest.fixture
def run(tmp_path):
    def _run(records, tool="Bash", env=None, **extra):
        transcript = tmp_path / "t.jsonl"
        transcript.write_text("".join(json.dumps(r) + "\n" for r in records))
        call = {"session_id": "s1", "transcript_path": str(transcript), "tool_name": tool, "tool_input": {}, **extra}
        return subprocess.run(["bash", str(HOOKS / "answer-first.sh")], input=json.dumps(call), text=True,
                              capture_output=True, timeout=20,
                              env={**os.environ, "ANSWER_FIRST_STATE": str(tmp_path / "state"),
                                   "ANSWER_FIRST_LOG": str(tmp_path / "log"), **(env or {})})
    return _run


def test_unanswered_message_holds_the_next_tool_call(run, tmp_path):
    r = run([assistant(TOOL), RESULT, human("why are you defying me?")])
    assert r.returncode == 2
    assert "why are you defying me?" in r.stderr and "visible answer" in r.stderr
    log = (tmp_path / "log").read_text()
    assert "BLOCKED answer-first tool=Bash session=s1" in log and "defying" not in log


def test_thinking_and_tool_calls_are_not_an_answer(run):
    assert run([human(), assistant(THINK), assistant(TOOL), RESULT]).returncode == 2


def test_a_reply_cut_to_a_summary_is_not_an_answer_and_the_refusal_says_how_to_reply(run):
    # Claude Code 2.1.354 stored a reply written next to a tool call like this, without its text (2026-12-22).
    cut = {**assistant({"type": "thinking", "thinking": "The worker is stopped, so I'm re-checking."}),
           "thinkingDisplay": "updates"}
    r = run([human("how to start worker"), cut, assistant(TOOL)])
    assert r.returncode == 2 and "no tool call" in r.stderr


@pytest.mark.parametrize("after", [
    [assistant(say())],
    [assistant(say(), TOOL)],
    [assistant(THINK), assistant(say()), assistant(TOOL), RESULT],
    [{"type": "user", "message": {"role": "user", "content": "a new turn"}}],
])
def test_a_visible_reply_or_a_new_turn_frees_it(run, after):
    assert run([human(), *after]).returncode == 0


def test_blank_text_is_not_a_reply(run):
    assert run([human(), assistant(say("  \n"))]).returncode == 2


def test_a_second_message_needs_its_own_answer(run):
    r = run([human("first", "m1"), assistant(say()), assistant(TOOL), RESULT, human("second", "m2")])
    assert r.returncode == 2 and "second" in r.stderr


def test_messages_from_other_sessions_never_hold(run):
    assert run([peer()]).returncode == 0
    assert run([human(), assistant(say()), peer()]).returncode == 0


def test_a_later_peer_message_does_not_hide_williams(run):
    assert run([human(), assistant(TOOL), RESULT, peer()]).returncode == 2


def test_hook_text_after_the_message_does_not_count(run):
    hook_text = {"type": "attachment", "attachment": {"type": "hook_success", "content": "STANDING INSTRUCTION"}}
    meta = {"type": "user", "isMeta": True, "message": {"role": "user", "content": "skill text"}}
    assert run([human(), hook_text, meta]).returncode == 2


def test_subagents_and_questions_to_william_pass(run):
    assert run([human()], agent_id="a1").returncode == 0
    assert run([human()], tool="AskUserQuestion").returncode == 0


def test_a_subagents_text_is_not_an_answer(run):
    assert run([human(), {**assistant(say()), "isSidechain": True}]).returncode == 2


def test_one_message_can_hold_at_most_six_calls(run):
    codes = [run([human()]).returncode for _ in range(8)]
    assert codes == [2] * 6 + [0] * 2
    assert run([human("another", "m2")]).returncode == 2  # a new message starts a new count


def test_parallel_calls_share_one_count(tmp_path):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(json.dumps(human()) + "\n")
    call = json.dumps({"session_id": "s1", "transcript_path": str(transcript), "tool_name": "Bash"})
    env = {**os.environ, "ANSWER_FIRST_STATE": str(tmp_path / "state"), "ANSWER_FIRST_LOG": str(tmp_path / "log")}
    procs = [subprocess.Popen(["bash", str(HOOKS / "answer-first.sh")], stdin=subprocess.PIPE, text=True,
                              stderr=subprocess.DEVNULL, env=env) for _ in range(12)]
    for p in procs:
        p.stdin.write(call)
        p.stdin.close()
    assert sorted(p.wait(timeout=20) for p in procs) == [0] * 6 + [2] * 6


def test_state_never_holds_williams_words(run, tmp_path):
    r = human("a private thing")
    del r["attachment"]["source_uuid"], r["uuid"]
    assert run([r]).returncode == 2
    for f in (tmp_path / "state").iterdir():
        assert "private" not in f.name + f.read_text()


def test_unicode_line_separator_does_not_split_a_record(tmp_path):
    transcript = tmp_path / "t.jsonl"
    env = {**os.environ, "ANSWER_FIRST_STATE": str(tmp_path / "state"), "ANSWER_FIRST_LOG": str(tmp_path / "log")}
    call = json.dumps({"session_id": "s1", "transcript_path": str(transcript), "tool_name": "Bash"})
    for records, code in (([human("first\u2028second")], 2), ([human("x"), assistant(say("a\u2028b"))], 0)):
        transcript.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
        r = subprocess.run(["bash", str(HOOKS / "answer-first.sh")], input=call, text=True, capture_output=True,
                           timeout=20, env=env)
        assert r.returncode == code


def test_off_switch(run):
    assert run([human()], env={"ANSWER_FIRST": "off"}).returncode == 0


def test_a_picture_without_text_still_holds(run):
    r = human()
    r["attachment"]["prompt"] = [{"type": "image", "source": {}}]
    assert run([r]).returncode == 2


@pytest.mark.parametrize("stdin", ["", "not json", "[]", '{"session_id": "s", "transcript_path": "/nope/x.jsonl"}'])
def test_bad_input_fails_open(stdin, tmp_path):
    r = subprocess.run(["bash", str(HOOKS / "answer-first.sh")], input=stdin, text=True, capture_output=True,
                       timeout=20, env={**os.environ, "ANSWER_FIRST_STATE": str(tmp_path)})
    assert r.returncode == 0


def test_broken_lines_and_unwritable_state_fail_open(run, tmp_path):
    (tmp_path / "file").write_text("")
    assert run([human()], env={"ANSWER_FIRST_STATE": str(tmp_path / "file" / "x")}).returncode == 0


def test_missing_judge_fails_open(tmp_path):
    shutil.copy(HOOKS / "answer-first.sh", tmp_path / "answer-first.sh")
    r = subprocess.run(["bash", str(tmp_path / "answer-first.sh")], input="{}", text=True, capture_output=True, timeout=20)
    assert r.returncode == 0


def test_message_is_found_behind_a_long_transcript(run):
    big = {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t0", "content": "x" * 5_000_000}]}}
    assert run([big, human(), assistant(TOOL), RESULT]).returncode == 2


# Claude Code writes a message's records about 90 ms after its PreToolUse hooks start (q163).

@pytest.fixture
def run_late(tmp_path):
    def _run(*batches):
        """Start the hook for call t1 on an unanswered message, then append each batch 0.3 s apart."""
        transcript = tmp_path / "t.jsonl"
        transcript.write_text(json.dumps(human()) + "\n")
        call = {"session_id": "s1", "transcript_path": str(transcript), "tool_name": "Bash", "tool_use_id": "t1"}
        p = subprocess.Popen(["bash", str(HOOKS / "answer-first.sh")], stdin=subprocess.PIPE, text=True,
                             stderr=subprocess.PIPE,
                             env={**os.environ, "ANSWER_FIRST_STATE": str(tmp_path / "state"),
                                  "ANSWER_FIRST_LOG": str(tmp_path / "log")})
        p.stdin.write(json.dumps(call))
        p.stdin.close()
        for batch in batches:
            time.sleep(0.3)
            with open(transcript, "a") as f:
                f.write("".join(json.dumps(r) + "\n" for r in batch))
        err = p.stderr.read()
        return p.wait(timeout=20), err
    return _run


def test_a_reply_written_after_the_hook_starts_counts(run_late, tmp_path):
    assert run_late([assistant(say()), assistant(TOOL)])[0] == 0
    assert not (tmp_path / "state").exists()  # and it uses up none of the six refusals


def test_a_late_call_without_a_reply_is_still_held(run_late):
    code, err = run_late([assistant(THINK), assistant(TOOL)])
    assert code == 2 and "not in the transcript" not in err


def test_only_this_calls_own_record_ends_the_wait(run_late):
    other = {**TOOL, "id": "t0", "input": {"command": "echo t1"}}
    assert run_late([assistant(other)], [assistant(say()), assistant(TOOL)])[0] == 0


def test_a_call_that_is_never_recorded_is_held_and_says_so(run_late):
    start = time.monotonic()
    code, err = run_late()
    assert code == 2 and "not in the transcript" in err
    assert time.monotonic() - start < 8  # the installer gives the hook 10 s
