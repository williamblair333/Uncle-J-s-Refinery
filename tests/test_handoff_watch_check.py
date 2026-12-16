"""handoff-watch-check Stop hook: a run file handed to William needs a watch on william-run.log."""
import importlib
import json
import os
from pathlib import Path
import subprocess

import pytest

REPO = Path(__file__).resolve().parent.parent
WRAPPER = REPO / "hooks" / "discipline" / "handoff-watch-check.sh"
LOGGED = "LOG=$HOME/.local/state/quality-framework/william-run.log\necho hi >> \"$LOG\"\n"


@pytest.fixture
def checker(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HANDOFF_WATCH_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.delenv("HANDOFF_WATCH_CHECK", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    (tmp_path / "home").mkdir()
    return importlib.import_module("handoff_watch_check")


def run_file(tmp_path, name="qfrun", body=LOGGED):
    path = tmp_path / "home" / name
    path.write_text(body)
    return path


def prompt(text="go"):
    return {"type": "user", "message": {"role": "user", "content": text}}


def tool_result():
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t", "content": "ok"}]}}


def tool_use(name, **inp):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t", "name": name, "input": inp}]}}


def say(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": text}]}}


MONITOR = tool_use("Monitor", command="tail -F ~/.local/state/quality-framework/william-run.log "
                   "| grep --line-buffered '=== '", description="run log", timeout_ms=1800000)
BG_BASH = tool_use("Bash", command="until grep -q '=== DONE' ~/.local/state/quality-framework/"
                   "william-run.log; do sleep 5; done", run_in_background=True)
FG_BASH = tool_use("Bash", command="tail -3 ~/.local/state/quality-framework/william-run.log")


def hook(tmp_path, entries, message):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("".join(json.dumps(e) + "\n" for e in [*entries, say(message)]))
    return {"transcript_path": str(transcript), "last_assistant_message": message,
            "cwd": str(tmp_path)}


HANDOFF = "Run this:\n```\nbash ~/qfrun\n```\nSay done when it ends."


def test_handoff_without_watch_blocks_and_logs(checker, tmp_path):
    run_file(tmp_path)
    verdict = checker.decide(hook(tmp_path, [prompt()], HANDOFF))
    assert verdict["decision"] == "block"
    assert "~/qfrun" in verdict["reason"]
    assert "arm a Monitor on william-run.log" in verdict["reason"]
    logged = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert logged[0]["files"] == ["~/qfrun"]


def test_monitor_after_prompt_passes(checker, tmp_path):
    run_file(tmp_path)
    assert checker.decide(hook(tmp_path, [prompt(), MONITOR, tool_result()], HANDOFF)) is None


def test_background_bash_after_prompt_passes(checker, tmp_path):
    run_file(tmp_path)
    assert checker.decide(hook(tmp_path, [prompt(), BG_BASH, tool_result()], HANDOFF)) is None


def test_foreground_bash_is_not_a_watch(checker, tmp_path):
    run_file(tmp_path)
    assert checker.decide(hook(tmp_path, [prompt(), FG_BASH, tool_result()], HANDOFF))


def test_watch_armed_before_last_prompt_blocks(checker, tmp_path):
    run_file(tmp_path)
    entries = [prompt("first"), MONITOR, tool_result(), prompt("second")]
    assert checker.decide(hook(tmp_path, entries, HANDOFF))["decision"] == "block"


@pytest.mark.parametrize("notice", [
    "<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>",
    "[SYSTEM NOTIFICATION - NOT USER INPUT]\nThis is an automated background-task event.",
    [{"type": "text", "text": "<task-notification> <task-id>b2</task-id> </task-notification>"}],
])
def test_background_notifications_are_not_williams_prompt(checker, tmp_path, notice):
    # 12-16 13:24: a Monitor event landed as a user-type entry after the watch was armed and the hook
    # took it for William's last message, so the armed watch looked old.
    run_file(tmp_path)
    entries = [prompt(), MONITOR, tool_result(), prompt(notice)]
    assert checker.decide(hook(tmp_path, entries, HANDOFF)) is None


def test_tool_result_is_not_a_prompt(checker, tmp_path):
    run_file(tmp_path)
    entries = [prompt(), MONITOR, tool_result(), FG_BASH, tool_result()]
    assert checker.decide(hook(tmp_path, entries, HANDOFF)) is None


def test_file_not_logging_there_passes(checker, tmp_path):
    run_file(tmp_path, body="echo hello\n")
    assert checker.decide(hook(tmp_path, [prompt()], HANDOFF)) is None


def test_missing_file_passes(checker, tmp_path):
    assert checker.decide(hook(tmp_path, [prompt()], HANDOFF)) is None


@pytest.mark.parametrize("command", [
    "`sudo bash ~/qfrun`",
    "`bash $HOME/qfrun`",
    "\n```bash\nsudo bash ~/qfrun 2>&1\n```\n",
])
def test_command_forms(checker, tmp_path, command):
    run_file(tmp_path)
    assert checker.decide(hook(tmp_path, [prompt()], f"Run {command} now."))


def test_absolute_home_path(checker, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(checker, "_logs_there", lambda p: seen.append(p) or True)
    assert checker.decide(hook(tmp_path, [prompt()], "Run `bash /home/someone/qfrun` now."))
    assert seen == [Path("/home/someone/qfrun")]


def test_other_absolute_paths_dont_trigger(checker, tmp_path):
    path = run_file(tmp_path)
    assert checker.decide(hook(tmp_path, [prompt()], f"Run `bash {path}` now.")) is None


def test_plain_prose_and_quotes_dont_trigger(checker, tmp_path):
    run_file(tmp_path)
    text = "Earlier you ran bash ~/qfrun.\n> `bash ~/qfrun`\n"
    assert checker.decide(hook(tmp_path, [prompt()], text)) is None


def test_off_switch_and_stop_hook_active(checker, tmp_path, monkeypatch):
    run_file(tmp_path)
    h = hook(tmp_path, [prompt()], HANDOFF)
    assert checker.decide(dict(h, stop_hook_active=True)) is None
    monkeypatch.setenv("HANDOFF_WATCH_CHECK", "off")
    assert checker.decide(h) is None


def test_exception_fails_open(checker, tmp_path, monkeypatch):
    run_file(tmp_path)
    monkeypatch.setattr(checker, "_handed_files", lambda *a: 1 / 0)
    assert checker.decide(hook(tmp_path, [prompt()], HANDOFF)) is None
    logged = json.loads((tmp_path / "log.jsonl").read_text().splitlines()[-1])
    assert logged["error"] == "ZeroDivisionError"


def test_message_read_from_transcript_when_missing(checker, tmp_path):
    run_file(tmp_path)
    h = hook(tmp_path, [prompt()], HANDOFF)
    del h["last_assistant_message"]
    assert checker.decide(h)["decision"] == "block"


def test_no_transcript_stays_quiet(checker, tmp_path):
    run_file(tmp_path)
    assert checker.decide({"last_assistant_message": HANDOFF}) is None


def _run_wrapper(wrapper, payload, home):
    env = dict(os.environ, HOME=str(home), HANDOFF_WATCH_LOG=str(home / "log.jsonl"),
               CLAUDE_CODE_ENTRYPOINT="cli")
    env.pop("HANDOFF_WATCH_CHECK", None)
    return subprocess.run(["bash", str(wrapper)], input=json.dumps(payload), env=env,
                          capture_output=True, text=True, timeout=30)


def test_wrapper_parses():
    assert subprocess.run(["bash", "-n", str(WRAPPER)]).returncode == 0


def test_symlinked_wrapper_blocks(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "qfrun").write_text(LOGGED)
    link = tmp_path / "hooks" / "handoff-watch-check.sh"
    link.parent.mkdir()
    link.symlink_to(WRAPPER)
    r = _run_wrapper(link, hook(tmp_path, [prompt()], HANDOFF), home)
    assert r.returncode == 0
    assert json.loads(r.stdout)["decision"] == "block"
    assert _run_wrapper(link, {}, home).stdout == ""
