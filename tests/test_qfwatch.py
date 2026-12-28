"""qfwatch restarts a watched Claude session; these tests never touch the live one.

Every test runs against its own tmux server on a scratch socket, with a fake `claude` on PATH,
and its own copy of config/qfwatch.json pointing at scratch paths. Nothing here reads or writes
/srv/qf-mail, the qf tmux socket, or any real session's state.
"""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts/qfwatch"
SESSION = SCRIPTS / "qfsession.py"
WATCH = SCRIPTS / "qfwatch.sh"
PRECOMPACT = SCRIPTS / "precompact.py"
HEAD = "a" * 40

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed")


def tmux(socket, *args, check=True):
    result = subprocess.run(["tmux", "-S", str(socket), *args],
                            capture_output=True, text=True, check=False)
    if check:
        assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def run(config, *args, env=None, stdin=""):
    environment = {**os.environ, "QFWATCH_CONFIG": str(config), "PATH": os.environ["PATH"]}
    environment.update(env or {})
    return subprocess.run(["python3", "-I", str(args[0]), *args[1:]], input=stdin,
                          capture_output=True, text=True, check=False, env=environment)


@pytest.fixture
def world(tmp_path):
    """A scratch tmux server, a fake claude, a fake notifier, and a config that uses them."""
    socket = tmp_path / "tmux.sock"
    state = tmp_path / "state"
    state.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    fake_claude = binaries / "claude"
    fake_claude.write_text("#!/bin/bash\nsleep 300\n", encoding="utf-8")
    fake_claude.chmod(0o755)
    notifier = binaries / "notify"
    notifier.write_text(f"#!/bin/bash\ncat \"$1\" >> {state}/notified.txt\n", encoding="utf-8")
    notifier.chmod(0o755)
    samples = tmp_path / "samples"
    samples.mkdir()
    (state / "HANDOFF.md").write_text("the session's own handoff\n", encoding="utf-8")
    (tmp_path / "prompt-20261201T000000.txt").write_text(
        "ORDERS LINE ONE\nEND OF ORDERS\n\nthe job of the session being replaced\n\n"
        "--- facts ---\nfact one\n", encoding="utf-8")
    config = {
        "poll_seconds": 1, "restart_pct": 80, "min_restart_gap_seconds": 600,
        "handoff_max_age_seconds": 900, "sample_max_age_seconds": 600,
        "start_verify_seconds": 20, "precompact_block_seconds": 300,
        "targets": {"worker": {
            "tmux_socket": str(socket), "tmux_session": "scratch", "window_name": "qfa",
            "cwd": str(tmp_path), "window_env": {"PATH": f"{binaries}:{os.environ['PATH']}"},
            "state_file": str(state / "worker-restart"),
            "stamp_file": str(state / "qfastart.last"),
            "log_file": str(state / "restart.log"),
            "lock_file": str(state / "qfwatch.lock"),
            "context_state_dir": str(samples),
            "handoff_path": str(state / "HANDOFF.md"),
            "prompt_dir": str(tmp_path), "prompt_mode": "newest",
            "prompt_glob": "prompt-*.txt", "orders_end": "END OF ORDERS",
            "facts_start": "--- facts ---",
            "resume_line": "Read {handoff} first, re-arm what it lists, and go on.",
            "claude_argv": [str(fake_claude)],
            "notify_argv": [str(notifier)],
            "mail_dir": str(tmp_path / "mail"), "transcript_dir": str(tmp_path / "chats"),
            "watch_pattern": "qfwatch-test-watch", "requires_handoff": True,
        }},
    }
    path = tmp_path / "qfwatch.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    tmux(socket, "new-session", "-d", "-s", "scratch", "-n", "qfa", "-c", str(tmp_path),
         "bash", "-c", f"PATH={binaries}:$PATH claude; sleep 300")
    for _ in range(40):
        if "claude" in tmux(socket, "list-panes", "-t", "scratch", "-F", "#{pane_pid}"):
            break
        time.sleep(0.25)
    time.sleep(1.5)
    yield {"config": path, "socket": socket, "state": state, "tmp": tmp_path,
           "samples": samples, "bin": binaries}
    subprocess.run(["tmux", "-S", str(socket), "kill-server"], capture_output=True, check=False)


def windows(socket):
    return [line.split(" ", 1) for line in
            tmux(socket, "list-windows", "-t", "scratch", "-F", "#{window_id} #{window_name}"
                 ).splitlines()]


def names(socket):
    return sorted(name for _, name in windows(socket))


def ask_restart(world):
    (world["state"] / "worker-restart").write_text("restart\n", encoding="utf-8")


def test_a_restart_starts_the_new_window_then_closes_the_old_one(world):
    before = [window for window, name in windows(world["socket"]) if name == "qfa"]
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0, result.stdout + result.stderr
    after = [window for window, name in windows(world["socket"]) if name == "qfa"]
    assert len(after) == 1, result.stdout
    assert after != before, "the old window should be gone and a new one in its place"
    assert "the new session is up" in result.stdout
    assert (world["state"] / "worker-restart").read_text(encoding="utf-8").strip() == "watch"
    assert "restart done" in (world["state"] / "restart.log").read_text(encoding="utf-8")


def test_a_new_window_that_does_not_start_leaves_the_old_session_running(world):
    config = json.loads(world["config"].read_text(encoding="utf-8"))
    config["targets"]["worker"]["claude_argv"] = [str(world["tmp"] / "no-such-claude")]
    config["start_verify_seconds"] = 3
    world["config"].write_text(json.dumps(config), encoding="utf-8")
    before = [window for window, name in windows(world["socket"]) if name == "qfa"]
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 2, result.stdout + result.stderr
    after = [window for window, name in windows(world["socket"]) if name == "qfa"]
    assert after == before, "the old window must survive a replacement that never came up"
    assert "could not start a replacement" in \
        (world["state"] / "notified.txt").read_text(encoding="utf-8")
    # The word stays, so the next tick tries again instead of the session waiting for nothing.
    assert (world["state"] / "worker-restart").read_text(encoding="utf-8").strip() == "restart"


def test_no_handoff_means_no_restart(world):
    (world["state"] / "HANDOFF.md").unlink()
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 1
    assert "no handoff" in result.stdout
    assert names(world["socket"]) == ["qfa"]


def test_a_handoff_older_than_the_limit_means_no_restart(world):
    old = time.time() - 3600
    os.utime(world["state"] / "HANDOFF.md", (old, old))
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 1
    assert "minutes old" in result.stdout
    assert names(world["socket"]) == ["qfa"]


def test_a_second_restart_within_ten_minutes_is_refused(world):
    (world["state"] / "qfastart.last").write_text(f"{int(time.time()) - 60}\n", encoding="utf-8")
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 1
    assert "not starting another within 600s" in result.stdout
    assert names(world["socket"]) == ["qfa"]


def test_a_request_older_than_the_last_restart_is_ignored(world):
    state = world["state"] / "worker-restart"
    state.write_text("restart\n", encoding="utf-8")
    old = time.time() - 300
    os.utime(state, (old, old))
    (world["state"] / "qfastart.last").write_text(f"{int(time.time()) - 120}\n", encoding="utf-8")
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0
    assert "an old request" in result.stdout
    assert names(world["socket"]) == ["qfa"]
    assert state.read_text(encoding="utf-8").strip() == "watch"


def test_another_session_window_survives_a_restart(world):
    tmux(world["socket"], "new-window", "-d", "-t", "scratch", "-n", "qfwatch-worker",
         "bash", "-c", "sleep 300")
    tmux(world["socket"], "new-window", "-d", "-t", "scratch", "-n", "williams-own",
         "bash", "-c", "sleep 300")
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0, result.stdout + result.stderr
    assert names(world["socket"]) == ["qfa", "qfwatch-worker", "williams-own"]


def test_close_never_names_a_window_of_another_target(world):
    tmux(world["socket"], "new-window", "-d", "-t", "scratch", "-n", "williams-own",
         "bash", "-c", "sleep 300")
    tmux(world["socket"], "new-window", "-d", "-t", "scratch", "-n", "qfa",
         "bash", "-c", "sleep 300")
    result = run(world["config"], SESSION, "close", "--target", "worker", "--dry-run")
    assert result.returncode == 0
    assert "williams-own" not in result.stdout
    assert len([line for line in result.stdout.splitlines() if "would close" in line]) == 1
    assert names(world["socket"]) == ["qfa", "qfa", "williams-own"]


def write_sample(world, pct, age=0):
    (world["samples"] / "session.json").write_text(
        json.dumps({"pct": pct, "input_tokens": 123456, "ts": time.time() - age}),
        encoding="utf-8")


def test_a_sample_at_eighty_percent_restarts_without_the_session_asking(world):
    write_sample(world, 81)
    (world["state"] / "HANDOFF.md").unlink()          # the session wrote none
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "the context is at 81%" in result.stdout
    handoff = (world["state"] / "HANDOFF.md").read_text(encoding="utf-8")
    assert "Handoff written by qfwatch" in handoff
    assert names(world["socket"]) == ["qfa"]


def test_a_sample_below_the_threshold_changes_nothing(world):
    write_sample(world, 42)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0
    assert result.stdout == ""
    assert not (world["state"] / "notified.txt").exists()


def test_a_running_session_with_no_sample_is_a_fault(world):
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0
    assert "no context sample" in (world["state"] / "notified.txt").read_text(encoding="utf-8")


def test_a_stale_sample_is_a_fault_not_a_silence(world):
    write_sample(world, 42, age=4000)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0
    assert "is stale" in (world["state"] / "notified.txt").read_text(encoding="utf-8")


def test_no_claude_running_means_no_fault_and_no_restart(world):
    tmux(world["socket"], "kill-window", "-t", "qfa", check=False)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0
    assert not (world["state"] / "notified.txt").exists()


def test_the_new_prompt_keeps_the_orders_and_the_facts_but_not_the_old_job(world):
    ask_restart(world)
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 0
    prompts = sorted(world["tmp"].glob("prompt-*.txt"))
    assert len(prompts) == 2, prompts
    text = prompts[-1].read_text(encoding="utf-8")
    assert text.startswith("ORDERS LINE ONE\nEND OF ORDERS")
    assert "--- facts ---\nfact one" in text
    assert "the job of the session being replaced" not in text
    assert str(world["state"] / "HANDOFF.md") in text
    assert prompts[-1].stat().st_mode & 0o777 == 0o600


def test_the_handoff_names_the_watchers_and_the_unanswered_mail(world):
    (world["tmp"] / "mail").mkdir()
    (world["tmp"] / "mail" / "20261228-a-job.json").write_text("{}", encoding="utf-8")
    (world["tmp"] / "chats").mkdir()
    (world["tmp"] / "chats" / "session.jsonl").write_text("{}", encoding="utf-8")
    watcher = world["tmp"] / "a-qfwatch-test-watch.py"
    watcher.write_text("import time\ntime.sleep(300)\n", encoding="utf-8")
    process = subprocess.Popen(["python3", str(watcher), "1043", HEAD],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.5)
        result = run(world["config"], SESSION, "handoff", "--target", "worker",
                     "--reason", "a test")
        assert result.returncode == 0, result.stderr
    finally:
        process.terminate()
        process.wait(timeout=10)
    text = (world["state"] / "HANDOFF.md").read_text(encoding="utf-8")
    assert f"PR 1043 head {HEAD}" in text
    assert "20261228-a-job.json" in text
    assert "session.jsonl" in text
    assert "mailbox Monitor" in text


def test_the_backstop_writes_a_handoff_and_blocks_automatic_compaction(world):
    (world["state"] / "HANDOFF.md").unlink()
    event = json.dumps({"hook_event_name": "PreCompact", "trigger": "auto",
                        "custom_instructions": None, "session_id": "abc"})
    result = run(world["config"], PRECOMPACT, env={"QFWATCH_TARGET": "worker"}, stdin=event)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "qfwatch is restarting this session" in result.stderr
    assert "Handoff written by qfwatch" in \
        (world["state"] / "HANDOFF.md").read_text(encoding="utf-8")
    assert (world["state"] / "worker-restart").read_text(encoding="utf-8").strip() == "restart"


def test_the_backstop_keeps_blocking_while_the_window_lasts(world):
    event = json.dumps({"hook_event_name": "PreCompact", "trigger": "auto"})
    first = run(world["config"], PRECOMPACT, env={"QFWATCH_TARGET": "worker"}, stdin=event)
    second = run(world["config"], PRECOMPACT, env={"QFWATCH_TARGET": "worker"}, stdin=event)
    assert (first.returncode, second.returncode) == (2, 2), second.stdout + second.stderr


def test_the_backstop_gives_up_after_the_window_and_says_so(world):
    config = json.loads(world["config"].read_text(encoding="utf-8"))
    config["precompact_block_seconds"] = 1
    world["config"].write_text(json.dumps(config), encoding="utf-8")
    (world["state"] / "precompact-first.txt").write_text(
        f"{int(time.time()) - 5}\n", encoding="utf-8")
    event = json.dumps({"hook_event_name": "PreCompact", "trigger": "auto"})
    result = run(world["config"], PRECOMPACT, env={"QFWATCH_TARGET": "worker"}, stdin=event)
    assert result.returncode == 0, result.stderr
    assert str(world["state"] / "HANDOFF.md") in result.stdout
    assert "gave up holding off compaction" in \
        (world["state"] / "notified.txt").read_text(encoding="utf-8")


def test_the_backstop_leaves_a_manual_compaction_and_other_sessions_alone(world):
    manual = json.dumps({"hook_event_name": "PreCompact", "trigger": "manual",
                         "custom_instructions": "keep the test plan"})
    result = run(world["config"], PRECOMPACT, env={"QFWATCH_TARGET": "worker"}, stdin=manual)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    auto = json.dumps({"hook_event_name": "PreCompact", "trigger": "auto"})
    unset = run(world["config"], PRECOMPACT, env={"QFWATCH_TARGET": ""}, stdin=auto)
    assert (unset.returncode, unset.stdout, unset.stderr) == (0, "", "")
    assert not (world["state"] / "worker-restart").exists()


def test_the_watcher_script_runs_one_pass_and_an_unknown_target_is_an_error(world):
    write_sample(world, 42)
    result = subprocess.run(["bash", str(WATCH), "--target", "worker", "--once"],
                            capture_output=True, text=True, check=False,
                            env={**os.environ, "QFWATCH_CONFIG": str(world["config"])})
    assert result.returncode == 0, result.stdout + result.stderr
    missing = subprocess.run(["python3", "-I", str(SESSION), "tick", "--target", "nobody"],
                             capture_output=True, text=True, check=False,
                             env={**os.environ, "QFWATCH_CONFIG": str(world["config"])})
    assert missing.returncode != 0
    assert "no target named" in missing.stderr


def test_the_shipped_config_describes_both_sessions():
    config = json.loads((ROOT / "config/qfwatch.json").read_text(encoding="utf-8"))
    assert set(config["targets"]) == {"manager", "worker"}
    for name, target in config["targets"].items():
        for key in ("tmux_session", "window_name", "cwd", "state_file", "stamp_file",
                    "lock_file", "context_state_dir", "handoff_path", "claude_argv"):
            assert target.get(key) not in (None, ""), f"{name} has no {key}"
    assert config["targets"]["manager"]["requires_handoff"] is False
    assert config["targets"]["worker"]["requires_handoff"] is True
    assert config["restart_pct"] >= config["targets"]["worker"].get("restart_pct", 0)


def test_the_hook_check_reports_a_settings_file_without_the_markers(tmp_path):
    home = tmp_path / ".claude"
    home.mkdir()
    (home / "settings.json").write_text("{}", encoding="utf-8")
    result = subprocess.run(["python3", "-I", str(SESSION), "check-hook"],
                            capture_output=True, text=True, check=False,
                            env={**os.environ, "CLAUDE_HOME": str(home)})
    assert result.returncode == 1
    assert "context-pct-statusline is not wired" in result.stdout
    assert "context-pct-prompt is not wired" in result.stdout


def test_the_threshold_text_tells_a_watched_session_to_ask_for_a_restart(tmp_path):
    """prompt_hook names qfwatch for a watched session, and William for everyone else."""
    sample = {"pct": 85, "ts": time.time(), "usage": {}}
    state = tmp_path / "state"
    state.mkdir()
    (state / "test-session.json").write_text(json.dumps(sample), encoding="utf-8")
    config = json.loads((ROOT / "config/context-pct.json").read_text(encoding="utf-8"))
    config["state_dir"] = "state/qfwatch-test"
    checkout = tmp_path / "checkout"
    shutil.copytree(ROOT / "scripts/context_pct", checkout / "scripts/context_pct")
    (checkout / "config").mkdir()
    (checkout / "config/context-pct.json").write_text(json.dumps(config), encoding="utf-8")
    shutil.copy(ROOT / "config/qfwatch.json", checkout / "config/qfwatch.json")
    samples = checkout / "state/qfwatch-test"
    samples.mkdir(parents=True)
    (samples / "test-session.json").write_text(json.dumps(sample), encoding="utf-8")
    event = json.dumps({"session_id": "test-session"})

    def ask(env):
        # No -I: the hook runs as `python3 prompt_hook.py`, which needs its own directory on sys.path.
        return subprocess.run(["python3", str(checkout / "scripts/context_pct/prompt_hook.py")],
                              input=event, capture_output=True, text=True, check=False,
                              env={**os.environ, **env}).stdout

    watched = ask({"QFWATCH_TARGET": "worker"})
    assert "write the single word restart into" in watched
    assert "qfwatch replaces this session" in watched
    assert "give William the restart line" not in watched
    plain = ask({"QFWATCH_TARGET": ""})
    assert "give William the restart line" in plain
    assert "qfwatch" not in plain
