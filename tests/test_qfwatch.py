"""qfwatch restarts a watched Claude session; these tests never touch the live one.

Every test runs against its own tmux server on a scratch socket, with a fake `claude` on PATH,
and its own copy of config/qfwatch.json pointing at scratch paths. Nothing here reads or writes
/srv/qf-mail, the qf tmux socket, or any real session's state.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/qfwatch"))
import qfsession  # noqa: E402
SCRIPTS = ROOT / "scripts/qfwatch"
SESSION = SCRIPTS / "qfsession.py"
WATCH = SCRIPTS / "qfwatch.sh"
PRECOMPACT = SCRIPTS / "precompact.py"
HEAD = "a" * 40
SESSION_ID = "11111111-2222-3333-4444-555555555555"


def target_of(world):
    """The target dict as qfsession reads it, for the calls that are not subcommands."""
    qfsession.CONFIG_PATH = world["config"]
    return qfsession.load_config()["targets"]["worker"]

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


def wait_for_claude(fake_claude, seconds=10):
    """Wait for the fake claude to be running, rather than sleeping a fixed time."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if subprocess.run(["pgrep", "-f", str(fake_claude)],
                          capture_output=True, check=False).returncode == 0:
            return
        time.sleep(0.05)
    raise AssertionError(f"the fake claude at {fake_claude} never started")


@pytest.fixture
def world(tmp_path):
    """A scratch tmux server, a fake claude, a fake notifier, and a config that uses them."""
    socket = tmp_path / "tmux.sock"
    state = tmp_path / "state"
    state.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    fake_claude = binaries / "claude"
    chats = tmp_path / "chats"
    chats.mkdir()
    fake_claude.write_text(
        "#!/bin/bash\n"
        "# Stand in for claude: record the transcript of the --session-id it was given, late,\n"
        "# because the real one writes it only after its SessionStart hooks have run.\n"
        'while [ $# -gt 0 ]; do [ "$1" = --session-id ] && id=$2; shift; done\n'
        f"sleep $(cat {tmp_path}/transcript-delay)\n"
        f'[ -n "${{id:-}}" ] && echo "{{}}" > {chats}/"$id".jsonl\n'
        "sleep 300\n", encoding="utf-8")
    fake_claude.chmod(0o755)
    (tmp_path / "transcript-delay").write_text("0.3", encoding="utf-8")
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
        "start_verify_seconds": 10, "start_settle_seconds": 0.1,
        "transcript_wait_seconds": 10, "stale_grace_seconds": 0, "precompact_block_seconds": 300,
        "targets": {"worker": {
            "tmux_socket": str(socket), "tmux_session": "scratch", "window_name": "qfa",
            "cwd": str(tmp_path), "window_env": {"PATH": f"{binaries}:{os.environ['PATH']}"},
            "state_file": str(state / "worker-restart"),
            "stamp_file": str(state / "qfastart.last"),
            "success_file": str(state / "qfastart.done"),
            "fault_file": str(state / "fault.json"),
            "log_file": str(state / "restart.log"),
            "lock_file": str(state / "qfwatch.lock"),
            "context_state_dir": str(samples),
            "handoff_path": str(state / "HANDOFF.md"),
            "auto_handoff_path": str(state / "HANDOFF.auto.md"),
            "prompt_dir": str(tmp_path), "prompt_mode": "newest",
            "prompt_glob": "prompt-*.txt", "orders_end": "END OF ORDERS",
            "facts_start": "--- facts ---",
            "resume_line": "Read {handoff} first, then {auto_handoff} if it is newer.",
            "shell_argv": ["bash", "-c"], "ensure_session": False, "sample_fallback": True,
            "claude_argv": [str(fake_claude)],
            "notify_argv": [str(notifier)],
            "mail_dir": str(tmp_path / "mail"), "transcript_dir": str(chats),
            "watch_pattern": "qfwatch-test-watch", "requires_handoff": True,
        }},
    }
    path = tmp_path / "qfwatch.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    tmux(socket, "new-session", "-d", "-s", "scratch", "-n", "qfa", "-c", str(tmp_path),
         "bash", "-c", f"PATH={binaries}:$PATH claude; sleep 300")
    wait_for_claude(fake_claude)
    yield {"config": path, "socket": socket, "state": state, "tmp": tmp_path,
           "samples": samples, "bin": binaries, "chats": chats, "claude": fake_claude}
    subprocess.run(["tmux", "-S", str(socket), "kill-server"], capture_output=True, check=False)


def configure(world, **changes):
    """Change the scratch config: worker={...} for the target, anything else at the top."""
    config = json.loads(world["config"].read_text(encoding="utf-8"))
    config["targets"]["worker"].update(changes.pop("worker", {}))
    config.update(changes)
    world["config"].write_text(json.dumps(config), encoding="utf-8")


def run_session_with_id(world, session_id=SESSION_ID):
    """Put a claude started with --session-id in the window, as qfwatch leaves it."""
    tmux(world["socket"], "respawn-window", "-k", "-t", "=scratch:qfa", "bash", "-c",
         f"{world['claude']} --session-id {session_id}; sleep 300")
    transcript = world["chats"] / f"{session_id}.jsonl"
    deadline = time.time() + 10
    while not transcript.exists():
        assert time.time() < deadline, "the fake session wrote no transcript"
        time.sleep(0.05)
    return transcript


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


def test_a_restart_finds_claude_on_the_targets_path_not_the_watchers(world):
    """tmux gives a new window the PATH of the client that opens it and ignores `-e PATH=`."""
    configure(world, start_verify_seconds=2, worker={"claude_argv": ["claude"]})
    caller = os.pathsep.join(folder for folder in ("/usr/bin", "/bin")
                             if not (Path(folder) / "claude").exists())
    assert shutil.which("claude", path=caller) is None and shutil.which("tmux", path=caller)
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker", env={"PATH": caller})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "the new session is up" in result.stdout


def test_a_new_window_that_does_not_start_leaves_the_old_session_running(world):
    config = json.loads(world["config"].read_text(encoding="utf-8"))
    config["targets"]["worker"]["claude_argv"] = [str(world["tmp"] / "no-such-claude")]
    config["start_verify_seconds"] = 1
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


@pytest.mark.parametrize("own", ["missing", "an hour old"])
def test_a_missing_or_old_handoff_does_not_leave_the_request_standing(world, own):
    """Refusing left the word in place for good, kept the 80% check from running, told nobody."""
    handoff = world["state"] / "HANDOFF.md"
    if own == "missing":
        handoff.unlink()
    else:
        old = time.time() - 3600
        os.utime(handoff, (old, old))
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "the new session is up" in result.stdout
    assert "asked by the session" in \
        (world["state"] / "HANDOFF.auto.md").read_text(encoding="utf-8")
    assert handoff.exists() == (own != "missing")
    if handoff.exists():
        assert handoff.read_text(encoding="utf-8") == "the session's own handoff\n"


def test_a_start_that_keeps_failing_is_still_tried_when_the_handoff_has_aged(world):
    configure(world, start_verify_seconds=0.4,
              worker={"claude_argv": [str(world["tmp"] / "no-such-claude")]})
    ask_restart(world)
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 2
    old = time.time() - 1200                              # the third try, twenty minutes later
    os.utime(world["state"] / "HANDOFF.md", (old, old))
    (world["state"] / "qfastart.last").write_text(f"{int(time.time()) - 700}\n", encoding="utf-8")
    again = run(world["config"], SESSION, "tick", "--target", "worker")
    assert again.returncode == 2 and "starting the new session" in again.stdout, again.stdout
    (world["state"] / "qfastart.last").write_text(f"{int(time.time()) - 700}\n", encoding="utf-8")
    configure(world, start_verify_seconds=10, worker={"claude_argv": [str(world["claude"])]})
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 0


def test_a_fresh_handoff_is_not_joined_by_an_automatic_one(world):
    ask_restart(world)
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 0
    assert not (world["state"] / "HANDOFF.auto.md").exists()


def test_a_restart_without_a_prompt_file_is_reported(world):
    for path in world["tmp"].glob("prompt-*.txt"):
        path.unlink()
    ask_restart(world)
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 2
    assert names(world["socket"]) == ["qfa"]
    assert "could not start a replacement" in \
        (world["state"] / "notified.txt").read_text(encoding="utf-8")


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
    (world["state"] / "qfastart.done").write_text(f"{int(time.time()) - 120}\n", encoding="utf-8")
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


def test_close_never_names_a_window_of_another_target(world, capsys):
    tmux(world["socket"], "new-window", "-d", "-t", "scratch", "-n", "williams-own",
         "bash", "-c", "sleep 300")
    tmux(world["socket"], "new-window", "-d", "-t", "scratch", "-n", "qfa",
         "bash", "-c", "sleep 300")
    target = target_of(world)
    assert len(qfsession.windows(target)) == 2          # its own two, not the third
    qfsession.close(target, dry_run=True)
    printed = capsys.readouterr().out
    assert "williams-own" not in printed
    assert len([line for line in printed.splitlines() if "would close" in line]) == 1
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
    assert "Handoff written by qfwatch" in \
        (world["state"] / "HANDOFF.auto.md").read_text(encoding="utf-8")
    assert names(world["socket"]) == ["qfa"]


def test_the_automatic_handoff_never_overwrites_the_session_s_own(world):
    """MANAGER-HANDOFF.md is gitignored and hours of work; nothing automatic may touch it."""
    own = world["state"] / "HANDOFF.md"
    own.write_text("hours of work\n", encoding="utf-8")
    write_sample(world, 95)
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 0
    assert own.read_text(encoding="utf-8") == "hours of work\n"
    event = json.dumps({"hook_event_name": "PreCompact", "trigger": "auto"})
    run(world["config"], PRECOMPACT, env={"QFWATCH_TARGET": "worker"}, stdin=event)
    assert own.read_text(encoding="utf-8") == "hours of work\n"
    assert (world["state"] / "HANDOFF.auto.md").is_file()


def test_only_this_session_s_own_sample_counts(world):
    """Every session of every project writes here; the newest file is usually somebody else."""
    run_session_with_id(world)
    (world["samples"] / f"{SESSION_ID}.json").write_text(
        json.dumps({"pct": 40, "ts": time.time()}), encoding="utf-8")
    (world["samples"] / "another-project-session.json").write_text(
        json.dumps({"pct": 95, "ts": time.time() + 5}), encoding="utf-8")
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0
    assert "the context is at" not in result.stdout
    assert not (world["state"] / "HANDOFF.auto.md").exists()


def test_a_fault_is_reported_once_an_episode_not_once_a_tick(world):
    for _ in range(3):
        assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 0
    reported = (world["state"] / "notified.txt").read_text(encoding="utf-8")
    assert reported.count("no context sample") == 1
    write_sample(world, 42)                      # the fault clears
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 0
    assert not (world["state"] / "fault.json").exists()


def test_a_quick_exit_is_not_a_live_session(world):
    """A claude that dies after a second used to count as up, and the old window was closed."""
    quick = world["tmp"] / "quick" / "claude"      # the watcher looks for a process named claude
    quick.parent.mkdir()
    quick.write_text("#!/bin/bash\nsleep 0.8\n", encoding="utf-8")
    quick.chmod(0o755)
    config = json.loads(world["config"].read_text(encoding="utf-8"))
    config["targets"]["worker"]["claude_argv"] = [str(quick)]
    world["config"].write_text(json.dumps(config), encoding="utf-8")
    before = [window for window, name in windows(world["socket"]) if name == "qfa"]
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 2, result.stdout
    assert "did not last" in result.stdout
    assert [window for window, name in windows(world["socket"]) if name == "qfa"] == before


def test_a_session_without_its_transcript_is_not_a_live_session(world):
    mute = world["tmp"] / "mute" / "claude"      # the watcher looks for a process named claude
    mute.parent.mkdir()
    mute.write_text("#!/bin/bash\nsleep 300\n", encoding="utf-8")   # writes no transcript
    mute.chmod(0o755)
    configure(world, transcript_wait_seconds=1, worker={"claude_argv": [str(mute)]})
    before = [window for window, name in windows(world["socket"]) if name == "qfa"]
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 2, result.stdout
    assert "wrote no transcript" in result.stdout
    assert [window for window, name in windows(world["socket"]) if name == "qfa"] == before


def test_a_transcript_that_comes_late_is_waited_for(world):
    """claude writes it 21 to 26 s after the start on dma64, long after it has settled."""
    (world["tmp"] / "transcript-delay").write_text("2", encoding="utf-8")
    configure(world, start_settle_seconds=0.5)
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "the new session is up" in result.stdout
    assert names(world["socket"]) == ["qfa"]


def test_a_claude_that_dies_after_its_transcript_is_not_up(world, monkeypatch, capsys):
    """It dies once the watcher has seen it and waits for it to settle, however long that takes.

    Dying after a fixed 0.3 s failed under load: one poll took longer, so the watcher never saw
    it alive and said "no claude started" instead.
    """
    dying, die = world["tmp"] / "dying" / "claude", world["tmp"] / "die"
    dying.parent.mkdir()
    dying.write_text(world["claude"].read_text(encoding="utf-8")
                     .replace(f"sleep $(cat {world['tmp']}/transcript-delay)",
                              f"while [ ! -e {die} ]; do sleep 0.05; done")
                     .replace("sleep 300", "exit 1"), encoding="utf-8")
    dying.chmod(0o755)
    settle = 0.123                                 # no other wait in the watcher has this length
    configure(world, start_settle_seconds=settle, worker={"claude_argv": [str(dying)]})
    before, transcripts = windows(world["socket"]), set(world["chats"].iterdir())
    real_sleep = time.sleep

    def sleep(seconds):
        if seconds != settle:
            return real_sleep(seconds)
        die.touch()
        deadline = time.time() + 60
        while set(world["chats"].iterdir()) == transcripts or subprocess.run(
                ["pgrep", "-f", str(dying)], capture_output=True, check=False).returncode == 0:
            assert time.time() < deadline, "the fake claude did not write its transcript and die"
            real_sleep(0.05)

    ask_restart(world)
    target = target_of(world)
    monkeypatch.setattr(time, "sleep", sleep)
    code = qfsession.tick(qfsession.load_config(), target, "worker")
    out = capsys.readouterr().out
    assert code == 2, out
    assert "did not last" in out
    assert windows(world["socket"]) == before


@pytest.mark.parametrize("fallback", [True, False])
def test_a_session_started_by_hand_is_not_read_through_the_one_before_it(world, fallback):
    """The dead session's 95% sample is two minutes old; the new session has none yet."""
    configure(world, worker={"sample_fallback": fallback})
    (world["samples"] / f"{SESSION_ID}.json").write_text(
        json.dumps({"pct": 95, "ts": time.time() - 120}), encoding="utf-8")
    before = windows(world["socket"])
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 0
    assert windows(world["socket"]) == before
    assert not (world["state"] / "HANDOFF.auto.md").exists()
    # Its own first sample is what counts, and only where one account runs one session.
    (world["samples"] / "by-hand.json").write_text(
        json.dumps({"pct": 95, "ts": time.time()}), encoding="utf-8")
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 0
    assert (windows(world["socket"]) != before) == fallback


def test_a_session_that_only_just_started_is_not_a_fault_yet(world):
    configure(world, stale_grace_seconds=60)
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 0
    assert not (world["state"] / "notified.txt").exists()


def test_a_tmux_session_with_a_longer_name_is_never_touched(world):
    """tmux's `-t scratch` also matches scratch-other once scratch itself is gone."""
    tmux(world["socket"], "new-session", "-d", "-s", "scratch-other", "-n", "qfa", "sleep 300")
    tmux(world["socket"], "kill-session", "-t", "=scratch")
    other = tmux(world["socket"], "list-windows", "-t", "=scratch-other:", "-F", "#{window_id}")
    assert qfsession.windows(target_of(world)) == []
    configure(world, worker={"ensure_session": True})
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0, result.stdout + result.stderr
    assert tmux(world["socket"], "list-windows", "-t", "=scratch-other:",
                "-F", "#{window_id}") == other
    assert tmux(world["socket"], "list-windows", "-t", "=scratch:", "-F", "#{window_name}"
                ).splitlines().count("qfa") == 1


def test_a_failed_restart_is_retried_rather_than_aged_out(world):
    """The attempt stamp paces retries; only a restart that happened ages a request out."""
    config = json.loads(world["config"].read_text(encoding="utf-8"))
    config["targets"]["worker"]["claude_argv"] = [str(world["tmp"] / "no-such-claude")]
    config["start_verify_seconds"] = 1
    world["config"].write_text(json.dumps(config), encoding="utf-8")
    ask_restart(world)
    assert run(world["config"], SESSION, "tick", "--target", "worker").returncode == 2
    assert not (world["state"] / "qfastart.done").exists()
    # Ten minutes later the watcher tries again instead of calling the word stale.
    (world["state"] / "qfastart.last").write_text(f"{int(time.time()) - 700}\n", encoding="utf-8")
    config["targets"]["worker"]["claude_argv"] = [str(world["claude"])]
    world["config"].write_text(json.dumps(config), encoding="utf-8")
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0, result.stdout
    assert "an old request" not in result.stdout
    assert "the new session is up" in result.stdout


def test_the_manager_start_puts_its_tmux_session_back(world):
    """qfmstart does `has-session || new-session`; the watcher must keep doing it."""
    config = json.loads(world["config"].read_text(encoding="utf-8"))
    config["targets"]["worker"].update({"ensure_session": True, "shell_argv": ["bash", "-lc"]})
    world["config"].write_text(json.dumps(config), encoding="utf-8")
    tmux(world["socket"], "kill-session", "-t", "scratch", check=False)
    ask_restart(world)
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "was gone: started it again" in result.stdout
    assert names(world["socket"]).count("qfa") == 1      # beside new-session's own shell window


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


def test_an_idle_session_with_an_old_sample_is_not_a_fault(world):
    """No status line is rendered while a session waits for its next prompt."""
    transcript = run_session_with_id(world)
    (world["samples"] / f"{SESSION_ID}.json").write_text(
        json.dumps({"pct": 42, "ts": time.time() - 4000}), encoding="utf-8")
    old = time.time() - 5000
    os.utime(transcript, (old, old))
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0
    assert not (world["state"] / "notified.txt").exists()


def test_a_working_session_whose_sample_stopped_moving_is_a_fault(world):
    run_session_with_id(world)
    (world["samples"] / f"{SESSION_ID}.json").write_text(
        json.dumps({"pct": 42, "ts": time.time() - 4000}), encoding="utf-8")
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0
    assert "is stale" in (world["state"] / "notified.txt").read_text(encoding="utf-8")


def stale_tick(world, transcript, written_ago, sample_ts, session_id=SESSION_ID):
    """One tick with a transcript last written that long ago; returns the fault mail so far."""
    (world["samples"] / f"{session_id}.json").write_text(
        json.dumps({"pct": 42, "ts": sample_ts}), encoding="utf-8")
    written = time.time() - written_ago
    os.utime(transcript, (written, written))
    result = run(world["config"], SESSION, "tick", "--target", "worker")
    assert result.returncode == 0, result.stderr
    mail = world["state"] / "notified.txt"
    return mail.read_text(encoding="utf-8") if mail.exists() else ""


def test_an_idle_session_that_wakes_is_not_a_fault_at_the_first_tick(world):
    """The transcript is written at once, the status line a moment later; a tick fell between."""
    configure(world, stale_grace_seconds=300)
    transcript = run_session_with_id(world)
    assert stale_tick(world, transcript, 0, time.time() - 4000) == ""


def test_a_woken_session_that_works_on_without_a_sample_is_a_fault(world):
    configure(world, stale_grace_seconds=300)
    transcript = run_session_with_id(world)
    sample_ts = time.time() - 4000
    assert stale_tick(world, transcript, 400, sample_ts) == ""
    assert stale_tick(world, transcript, 200, sample_ts) == ""
    assert "is stale" in stale_tick(world, transcript, 50, sample_ts)


def test_a_new_sample_starts_the_stale_clock_again(world):
    configure(world, stale_grace_seconds=300)
    transcript = run_session_with_id(world)
    sample_ts = time.time() - 4000
    assert stale_tick(world, transcript, 400, sample_ts) == ""
    assert stale_tick(world, transcript, 200, sample_ts) == ""
    assert stale_tick(world, transcript, 50, sample_ts + 1000) == ""


def test_a_new_session_id_starts_the_stale_clock_again(world):
    configure(world, stale_grace_seconds=300)
    transcript = run_session_with_id(world)
    sample_ts = time.time() - 4000
    assert stale_tick(world, transcript, 400, sample_ts) == ""
    assert stale_tick(world, transcript, 200, sample_ts) == ""
    other = SESSION_ID.replace("1", "9")
    transcript = run_session_with_id(world, other)
    assert stale_tick(world, transcript, 50, sample_ts, other) == ""


def test_a_session_that_went_idle_again_starts_the_stale_clock_again(world):
    """Two short wakes an hour apart are not an hour of work."""
    configure(world, stale_grace_seconds=300)
    transcript = run_session_with_id(world)
    sample_ts = time.time() - 8000
    assert stale_tick(world, transcript, 3600, sample_ts) == ""
    assert stale_tick(world, transcript, 0, sample_ts) == ""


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
    run_session_with_id(world)
    watcher = world["tmp"] / "a-qfwatch-test-watch.py"
    watcher.write_text("import time\ntime.sleep(300)\n", encoding="utf-8")
    process = subprocess.Popen(["python3", str(watcher), "1043", HEAD],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.5)
        qfsession.build_handoff(target_of(world), "a test")
    finally:
        process.terminate()
        process.wait(timeout=10)
    text = (world["state"] / "HANDOFF.auto.md").read_text(encoding="utf-8")
    assert f"PR 1043 head {HEAD}" in text
    assert "20261228-a-job.json" in text
    assert f"{SESSION_ID}.jsonl" in text
    assert "mailbox Monitor" in text


def test_the_backstop_writes_a_handoff_and_blocks_automatic_compaction(world):
    (world["state"] / "HANDOFF.md").unlink()
    event = json.dumps({"hook_event_name": "PreCompact", "trigger": "auto",
                        "custom_instructions": None, "session_id": "abc"})
    result = run(world["config"], PRECOMPACT, env={"QFWATCH_TARGET": "worker"}, stdin=event)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "qfwatch is restarting this session" in result.stderr
    assert "Handoff written by qfwatch" in \
        (world["state"] / "HANDOFF.auto.md").read_text(encoding="utf-8")
    assert not (world["state"] / "HANDOFF.md").exists()
    assert (world["state"] / "worker-restart").read_text(encoding="utf-8").strip() == "restart"


def test_the_backstop_names_the_transcript_it_was_given(world):
    """A session qfwatch did not start has no id to look its transcript up by."""
    (world["state"] / "HANDOFF.md").unlink()
    transcript = world["chats"] / "by-hand.jsonl"
    transcript.write_text("{}", encoding="utf-8")
    event = json.dumps({"hook_event_name": "PreCompact", "trigger": "auto",
                        "transcript_path": str(transcript)})
    run(world["config"], PRECOMPACT, env={"QFWATCH_TARGET": "worker"}, stdin=event)
    assert str(transcript) in (world["state"] / "HANDOFF.auto.md").read_text(encoding="utf-8")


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
    assert Path(config["targets"]["manager"]["auto_handoff_path"]).name in \
        config["targets"]["manager"]["prompt_text"]
    assert config["targets"]["manager"]["requires_handoff"] is False
    assert config["targets"]["worker"]["requires_handoff"] is True
    assert config["restart_pct"] >= config["targets"]["worker"].get("restart_pct", 0)


def test_every_shipped_target_tells_its_session_that_it_is_watched():
    # Without QFWATCH_TARGET the 70% text and the PreCompact backstop do nothing in that session.
    config = json.loads((ROOT / "config/qfwatch.json").read_text(encoding="utf-8"))
    for name, target in config["targets"].items():
        assert target["window_env"].get("QFWATCH_TARGET") == name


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


def test_install_settings_wires_the_backstop_and_check_hook_looks_for_it(tmp_path):
    """The backstop is no use unless it is in settings.json; one install does both halves."""
    home = tmp_path / ".claude"
    home.mkdir()
    (home / "settings.json").write_text("{}", encoding="utf-8")
    environment = {**os.environ, "CLAUDE_HOME": str(home)}
    install = subprocess.run(["python3", str(ROOT / "scripts/context_pct/install_settings.py"),
                              "install"], capture_output=True, text=True, check=False,
                             env=environment)
    assert install.returncode == 0, install.stderr
    settings = json.loads((home / "settings.json").read_text(encoding="utf-8"))
    precompact = settings["hooks"]["PreCompact"][0]["hooks"][0]["command"]
    assert precompact.endswith("# refinery:qfwatch-precompact")
    assert "qfwatch/precompact.py" in precompact
    checked = subprocess.run(["python3", "-I", str(SESSION), "check-hook"],
                             capture_output=True, text=True, check=False, env=environment)
    assert checked.returncode == 0, checked.stdout
    assert "the context hook and the backstop are wired" in checked.stdout
    uninstall = subprocess.run(["python3", str(ROOT / "scripts/context_pct/install_settings.py"),
                                "uninstall"], capture_output=True, text=True, check=False,
                               env=environment)
    assert uninstall.returncode == 0, uninstall.stderr
    assert json.loads((home / "settings.json").read_text(encoding="utf-8")) == {}


def test_the_shipped_worker_pattern_finds_a_watcher_in_the_workers_state_folder(tmp_path):
    """The worker's PR watch scripts live beside its state file; a pattern that misses them makes
    the automatic handoff say that no PR watcher was running."""
    worker = json.loads((ROOT / "config/qfwatch.json").read_text(encoding="utf-8"))[
        "targets"]["worker"]
    script = tmp_path / Path(worker["state_file"]).parent.name / "watch.py"
    script.parent.mkdir()
    script.write_text("import time\nprint('up', flush=True)\ntime.sleep(60)\n", encoding="utf-8")
    watcher = subprocess.Popen([sys.executable, str(script), "987654", HEAD],
                               stdout=subprocess.PIPE, text=True)
    try:
        assert watcher.stdout.readline() == "up\n"
        # Membership, not equality: a real watcher may be running on this machine.
        assert ("watch.py", "987654", HEAD) in qfsession.armed_watches(worker["watch_pattern"])
    finally:
        watcher.kill()
        watcher.communicate()
