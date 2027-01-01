"""handoff-watch-check Stop hook: a run file handed to William needs a watch on william-run.log."""
import importlib
import json
import os
from pathlib import Path
import subprocess
import time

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
    monkeypatch.delenv("PR_HANDOFF_CHECK", raising=False)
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
INCIDENT = ("Run this and paste what it prints:\n```\n"
            "sudo journalctl -u qf-merge.service --since -3min | grep Refinery\n```")


def test_journalctl_incident_blocks_once(checker, tmp_path):
    payload = hook(tmp_path, [prompt()], INCIDENT)
    verdict = checker.decide(payload)
    assert verdict and verdict["decision"] == "block"
    assert verdict["reason"] == (
        "Don't hand William a raw sudo command or ask him to paste output: get it yourself "
        "(agent worker, DB, logs), or wrap it in a ~/qf* script that writes === markers "
        "to william-run.log and arm a Monitor on that log.")
    assert checker.decide(dict(payload, stop_hook_active=True)) is None


@pytest.mark.parametrize("text", [
    "Run `sudo journalctl`", "```bash\necho hello\n  ! sudo journalctl\n```",
    "paste what it prints", "PASTE THE OUTPUT", "paste it here", "Send me the output",
    "run X and paste what it prints", "run this and paste it back here",
    "run X and paste the result", "run X and paste what you see",
    "run X and paste the output in your reply",
])
def test_raw_sudo_or_output_request_blocks(checker, tmp_path, text):
    assert checker.decide(hook(tmp_path, [prompt()], text))["decision"] == "block"


@pytest.mark.parametrize("text", [
    "Run and paste",
    "Generate a token in the web UI and paste it at a hidden prompt",
    "Generate a token and paste it at the `Paste qf-drift-ro:` prompt",
    "Generate a token and paste it at the ~/qfonboard hidden prompt",
    "Copy the value and paste it into the terminal",
    "Copy and paste the output in the script",
    "When the review is back, give me the file path or paste it here.",
    'It treats the words "paste it here" as asking you for command output.',
])
def test_paste_without_output_request_passes(checker, tmp_path, text):
    assert checker.decide(hook(tmp_path, [prompt()], text)) is None


@pytest.mark.parametrize("text", ["Run `bash ~/qfx3 check`", "the bot log is root-only (needs sudo)"])
def test_wrapper_or_sudo_prose_passes(checker, tmp_path, text):
    run_file(tmp_path, "qfx3")
    assert checker.decide(hook(tmp_path, [prompt(), MONITOR, MONITOR_STARTED], text)) is None


def test_pr_switch_disables_raw_sudo_and_output_check(checker, tmp_path, monkeypatch):
    monkeypatch.setenv("PR_HANDOFF_CHECK", "off")
    assert checker.decide(hook(tmp_path, [prompt()], INCIDENT)) is None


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


# q122: a watch counts only while it is live. Shapes as they reach the transcript (12-16 15:4x, ~/qfspore1).
def started(text):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t", "content": text}]}}


MONITOR_STARTED = started("Monitor started (task bf8nwuyhl, expires in 30m unless the source ends first; ...)")
BG_STARTED = started("Command running in background with ID: b35ckvnky. Output is being written to: /tmp/x")


def notice(task, body):
    return {"type": "user", "message": {"role": "user", "content":
            f"<task-notification>\n<task-id>{task}</task-id>\n{body}\n</task-notification>"}}


@pytest.mark.parametrize("watch, start, end", [
    (MONITOR, MONITOR_STARTED, notice("bf8nwuyhl", "<summary>Monitor event: \"run log\"</summary>\n"
                                      "<event>[Monitor expired after 30m with 8 events delivered. Re-arm it if "
                                      "you still need the watch.]</event>")),
    (BG_BASH, BG_STARTED, notice("b35ckvnky", "<status>completed</status>\n<summary>Background command done</summary>")),
    (BG_BASH, BG_STARTED, notice("b35ckvnky", "<status>failed</status>")),
    (MONITOR, MONITOR_STARTED, notice("bf8nwuyhl", "<status>killed</status>")),
    (MONITOR, MONITOR_STARTED, tool_use("TaskStop", task_id="bf8nwuyhl")),
])
def test_a_watch_that_has_ended_no_longer_counts(checker, tmp_path, watch, start, end):
    run_file(tmp_path)
    out = checker.decide(hook(tmp_path, [prompt(), watch, start, end], HANDOFF))
    assert out is not None and out["decision"] == "block"


EXPIRY = ("<task-notification>\n<task-id>bf8nwuyhl</task-id>\n<summary>Monitor event: \"run log\"</summary>\n"
          "<event>[Monitor expired after 30m with 9 events delivered. Re-arm it if you still need the watch.]</event>\n"
          "</task-notification>")


@pytest.mark.parametrize("end", [
    # The shapes this session's real transcript holds for a notification (12-16), not a user message.
    {"type": "queue-operation", "operation": "enqueue", "content": EXPIRY},
    {"type": "attachment", "attachment": {"type": "queued_command", "prompt": EXPIRY}},
])
def test_expiry_in_real_transcript_shapes_ends_the_watch(checker, tmp_path, end):
    run_file(tmp_path)
    out = checker.decide(hook(tmp_path, [prompt(), MONITOR, MONITOR_STARTED, end], HANDOFF))
    assert out is not None and out["decision"] == "block"


def test_one_entry_with_two_notifications_pairs_each_id_with_its_own_text(checker, tmp_path):
    run_file(tmp_path)
    both = {"type": "queue-operation", "content": "<task-notification>\n<task-id>bf8nwuyhl</task-id>\n"
            "<event>=== START QFX</event>\n</task-notification>\n<task-notification>\n<task-id>zzz999</task-id>\n"
            "<status>completed</status>\n</task-notification>"}
    assert checker.decide(hook(tmp_path, [prompt(), MONITOR, MONITOR_STARTED, both], HANDOFF)) is None


def test_a_monitor_event_keeps_the_watch_live(checker, tmp_path):
    run_file(tmp_path)
    event = notice("bf8nwuyhl", "<summary>Monitor event: \"run log\"</summary>\n<event>=== START QFX</event>")
    assert checker.decide(hook(tmp_path, [prompt(), MONITOR, MONITOR_STARTED, event], HANDOFF)) is None


def test_another_tasks_end_does_not_kill_this_watch(checker, tmp_path):
    run_file(tmp_path)
    other = notice("zzz999", "<status>completed</status>")
    assert checker.decide(hook(tmp_path, [prompt(), MONITOR, MONITOR_STARTED, other], HANDOFF)) is None


def test_rearmed_after_expiry_passes(checker, tmp_path):
    run_file(tmp_path)
    expired = notice("bf8nwuyhl", "<event>[Monitor expired after 30m with 0 events delivered.]</event>")
    again = started("Monitor started (task c0ffee123, expires in 30m)")
    entries = [prompt(), MONITOR, MONITOR_STARTED, expired, MONITOR, again]
    assert checker.decide(hook(tmp_path, entries, HANDOFF)) is None


def test_foreground_bash_is_not_a_watch(checker, tmp_path):
    run_file(tmp_path)
    assert checker.decide(hook(tmp_path, [prompt(), FG_BASH, tool_result()], HANDOFF))


def _at(entry, minute):
    return {**entry, "timestamp": f"2026-12-26T10:{minute:02d}:00.000Z"}


@pytest.mark.parametrize("watch, start, later, asked, blocked", [
    (MONITOR, "Monitor started (task m1, expires in 30m)", None, 29, False),
    (MONITOR, "Monitor started (task m1, expires in 30m)", None, 31, True),
    (MONITOR, "Monitor started (task m1, expires in 30m)", ("m1", "[Monitor expired after 30m]"), 20, True),
    (MONITOR, "Monitor started (task m1, expires in 30m)", ("m1", "<event>=== DONE x rc=0</event>"), 20, False),
    (MONITOR, "PreToolUse hook error: refused", None, 5, True),
    (tool_use("Monitor", command="tail -F william-run.log"), "Monitor started (task m1, expires in 5m)", None, 6, True),
    (BG_BASH, "Command running in background with ID: m1.", None, 5, True),
], ids=["live", "past-its-deadline", "expired", "event-only", "never-started", "default-five-minutes", "background-bash"])
def test_a_monitor_from_before_the_last_prompt(checker, tmp_path, watch, start, later, asked, blocked):
    run_file(tmp_path)
    entries = [_at(prompt(), 0), _at(watch, 0), _at(started(start), 0)]
    if later:
        entries.append(_at(notice(*later), 10))
    entries.append(_at(prompt("QF manager heartbeat"), asked))
    assert bool(checker.decide(hook(tmp_path, entries, HANDOFF))) is blocked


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


# 12-18 14:31: a Gitea web approval handed to William with nothing that merges it (#809, after #796 and #804).
# Since X3 (12-19) that is `bash ~/qfbg <owner>/<repo> <N> --head <sha>` in the same message; approval-watch is retired.
SHA = "c" * 40
ASK = ("I called you for one web approval, **#90901**.\n```\nhttps://gitea.home.arpa/bill/Uncle-J-s-Refinery/"
       "pulls/90901\n```\nApprove it under Review, then Approve.")
QFBG = f"\nThen run:\n```\nbash ~/qfbg bill/Uncle-J-s-Refinery 90901 --head {SHA}\n```"
AW_BG = tool_use("Bash", command="just approval-watch bill/Uncle-J-s-Refinery 90901", run_in_background=True)


def test_approval_ask_without_qfbg_blocks_and_logs(checker, tmp_path):
    verdict = checker.decide(hook(tmp_path, [prompt()], ASK))
    assert verdict["decision"] == "block"
    assert "bash ~/qfbg <owner>/<repo> 90901 --head" in verdict["reason"]
    logged = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert logged[0]["prs"] == ["90901"]


def test_approval_ask_with_the_qfbg_line_passes(checker, tmp_path):
    assert checker.decide(hook(tmp_path, [prompt()], ASK + QFBG)) is None


@pytest.mark.parametrize("line", [
    f"bash ~/qfbg bill/Uncle-J-s-Refinery 90902 --head {SHA}",     # another PR
    f"bash ~/qfbg bill/Uncle-J-s-Refinery 909011 --head {SHA}",    # a longer number
    "bash ~/qfbg bill/Uncle-J-s-Refinery 90901",                   # no --head
    f"bash ~/qfbg bill/Uncle-J-s-Refinery 90901 --head {SHA[:12]}",  # short sha
    f"bash ~/qfbg bill/Uncle-J-s-Refinery 90901 --head {SHA}0",    # 41 hex
], ids=["other-pr", "longer-number", "no-head", "short-sha", "too-long-sha"])
def test_a_qfbg_line_for_something_else_does_not_count(checker, tmp_path, line):
    assert checker.decide(hook(tmp_path, [prompt()], ASK + "\n" + line))["decision"] == "block"


def test_an_approval_watch_no_longer_counts(checker, tmp_path):
    entries = [prompt(), AW_BG, tool_result()]
    proc = subprocess.Popen(["bash", "-c", "sleep 30; :", "approval-watch", "bill/r", "90901"])
    try:
        time.sleep(0.2)
        assert checker.decide(hook(tmp_path, entries, ASK))["decision"] == "block"
    finally:
        proc.kill()
        proc.wait()


@pytest.mark.parametrize("other", ["#1109 is open and merges by itself.",
                                   "Approve #68 too, critical-tier: https://gitea.home.arpa/bill/r/pulls/68"])
def test_another_pr_that_merges_by_itself_does_not_excuse_this_one(checker, tmp_path, other):
    assert checker._unwatched_approvals(other + "\n\n" + ASK, []) == ["90901"]
    assert checker._unwatched_approvals(ASK + "\n\n" + other, []) == ["90901"]


def test_the_number_of_a_list_item_is_not_another_pr(checker):
    line = "**#2 Approve this** (critical-tier: the merge bot merges after your Approve)"
    assert checker._unwatched_approvals(line + "\n\n" + ASK, []) == []


def test_a_critical_tier_ask_needs_no_qfbg(checker, tmp_path):
    text = ASK + "\nIt is critical-tier, so the merge bot merges it after your Approve."
    assert checker.decide(hook(tmp_path, [prompt()], text)) is None


@pytest.mark.parametrize("line, blocked", [
    ("The merge bot does the rest.", False),
    ("The merge bot merges it once you approve.", False),
    ("They merge by themselves after that.", False),
    ("It then merges by itself.", False),
    ("It can't merge by itself.", True),
    ("The merge bot can never merge it.", True),
    ("It does not merge automatically.", True),
    ("It will never merge by itself.", True),
    ("It will not ever merge by itself.", True),
])
def test_an_ask_that_says_the_bot_merges(checker, tmp_path, line, blocked):
    assert bool(checker.decide(hook(tmp_path, [prompt()], f"{ASK}\n{line}"))) is blocked


@pytest.mark.parametrize("text", [
    "William approved #90901 (https://gitea.home.arpa/bill/r/pulls/90901); qfbg merged it.",
    "Opened https://gitea.home.arpa/bill/r/pulls/90901, merge-on-green.",
    "Approve it in the web page, please.",
], ids=["report", "no-ask", "no-link"])
def test_reports_and_linkless_text_pass(checker, tmp_path, text):
    assert checker.decide(hook(tmp_path, [prompt()], text)) is None


def test_every_linked_pr_needs_its_own_qfbg_line(checker, tmp_path):
    text = ASK + QFBG + "\nAlso approve https://gitea.home.arpa/bill/r/pulls/90903"
    verdict = checker.decide(hook(tmp_path, [prompt()], text))
    assert "90903" in verdict["reason"] and "90901" not in verdict["reason"]


def test_run_file_and_approval_ask_both_named(checker, tmp_path):
    run_file(tmp_path)
    verdict = checker.decide(hook(tmp_path, [prompt()], HANDOFF + "\n" + ASK))
    assert "~/qfrun" in verdict["reason"] and "90901" in verdict["reason"]


# PR mechanics handed to William (William 12-18: sessions open and merge their own PRs). Phrases from real
# transcripts (bench 12-17 + 12-18: me 55e16a6b, mafski e42e7e14, Klarheit, autark).
@pytest.mark.parametrize("text", [
    "The PR is ready for you to review and merge.",
    "Open https://gitea.home.arpa/bill/me/pulls/new/docs/x and click **Create** to open the pull request.",
    "On the PR page, click **Merge**, then delete the branch.",
    "I can't open the PR myself from here, so here's the link.",
    "Waiting on your go-ahead to merge #12.",
    "You'll need to merge the PR in the browser.",
    "Don't rebase, click Merge.",
    "Don't click Create; click Merge.",
    "Never click merge on #3. On #4, click merge.",
    "You need to click merge.",
    "Run this in your own terminal:\n```\ncurl -X POST .../api/v1/repos/bill/me/pulls/3/merge -d '{\"Do\":\"merge\"}'\n```",
], ids=["ready-for-you", "click-create", "click-merge", "i-cant", "your-go", "you-need-to", "not-rebase-but-merge",
        "not-create-but-merge", "second-one-is-an-ask", "need-to-click", "run-this-api"])
def test_pr_mechanics_handoff_blocks_and_logs(checker, tmp_path, text):
    verdict = checker.decide(hook(tmp_path, [prompt()], text))
    assert verdict["decision"] == "block"
    assert "`python3 $STACK_ROOT/scripts/agit_handoff.py --title T --body-file F` as bill on dma64" in verdict["reason"]
    assert "elsewhere `python3 $STACK_ROOT/scripts/gitea_pr.py open --repo bill/<repo>`" in verdict["reason"]
    assert "never to open, click merge or rebase" in verdict["reason"]
    logged = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert logged[0]["pr_handoff"]


@pytest.mark.parametrize("text", [
    "#811 is merged; I merged it with gitea_pr.py merge-when-ready.",
    "This touches a protected path (.gitea/workflows), so it needs your approval in the web page: ready for you to "
    "approve; then I break-glass merge it.",
    "Critical tier: reply approve 812 and I merge it.",
    "Opened PR #12. CI is running; I'll merge it when it's green.",
    "Merge-on-green is the manager's.",
    "We hit merge conflicts in the rebase; fixed them.",
    "I can't create the branch: permission denied, so I used a worktree.",
    "Click Review, then Approve. Don't click merge: the merge bot merges after your Approve.",
    "Don’t click **Merge**.",
    "You don't need to click merge.",
    "There's no need to press merge.",
], ids=["report", "protected-path", "critical-tier", "self-merge", "manager", "merge-conflicts", "branch-error",
        "dont-click", "curly-dont", "dont-need-to", "no-need-to"])
def test_allowed_or_self_service_text_passes(checker, tmp_path, text):
    assert checker.decide(hook(tmp_path, [prompt()], text)) is None


def test_pr_handoff_switch_turns_only_that_check_off(checker, tmp_path, monkeypatch):
    monkeypatch.setenv("PR_HANDOFF_CHECK", "off")
    assert checker.decide(hook(tmp_path, [prompt()], "The PR is ready for you to merge.")) is None
    run_file(tmp_path)
    assert checker.decide(hook(tmp_path, [prompt()], HANDOFF))["decision"] == "block"


def test_pr_handoff_is_once_per_turn(checker, tmp_path):
    payload = hook(tmp_path, [prompt()], "The PR is ready for you to merge.")
    payload["stop_hook_active"] = True
    assert checker.decide(payload) is None
