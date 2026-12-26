"""stall-guard's session-kill rule: a kill that would end other Claude sessions is stopped once.

2026-11-06: `kill -TERM` on the terminal ended seven other sessions with it.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1] / "hooks" / "discipline"
sys.path.insert(0, str(HOOKS))
import stall_guard as sg  # noqa: E402

# Terminal 8616 holds two shells with a session each. The hook (202) runs under session 200,
# which started 210. 300 is a session with no parent in sight. 400 is an unrelated program.
TABLE = {
    1: (0, "systemd"), 8616: (1, "tabby"),
    20: (8616, "bash"), 200: (20, "claude"), 201: (200, "bash"), 202: (201, "python3"), 210: (201, "claude"),
    30: (8616, "bash"), 301: (30, "claude"), 302: (301, "node"),
    300: (0, "claude"), 400: (1, "comfy"), 500: (99, "orphan"),
}
INCIDENT = ("kill -TERM 8616; python3 -c 'import time;time.sleep(5)'; if kill -0 8616 2>/dev/null; "
            "then echo 'still alive after TERM, sending KILL'; kill -KILL 8616; fi")


def ends(cmd):
    """The PIDs of the sessions the rule says this command ends."""
    found = sg.session_kills(cmd, table=TABLE, me=202)
    return [int(p) for p in found[0].split(":")[0].split(" ")[1].split(",")] if found else []


def test_the_incident_command_names_the_other_session():
    assert ends(INCIDENT) == [301]


@pytest.mark.parametrize("cmd", [
    "kill 301", "kill -9 301", "kill -s KILL 30", "kill -SIGTERM 400 301", "sleep 1 && kill 30",
    "sudo kill 8616", "bash -c 'kill 301'", "if true; then kill 301; fi", "killall tabby", "killall -9 tabby",
    "bash -lc 'kill 301'", "ssh pi true; kill 301", "ssh pi 'uptime' && kill 301", "ssh pi <<'E'\nls\nE\nkill 301",
    "killall -u bill tabby", "kill 301 2>/dev/null || true", "echo a\nkill 301", "(kill 301)", "timeout 5 kill 301",
])
def test_a_kill_that_reaches_a_session_is_seen(cmd):
    assert ends(cmd) == [301]


@pytest.mark.parametrize("cmd", [
    "kill 400", "kill 302",                     # nothing a session runs under
    "kill -0 8616", "kill -STOP 301", "kill -CONT 301", "kill -l",
    "kill 200", "kill 210", "kill 20",          # this session, and one it started
    "docker kill 301", "echo kill 301", "echo 'x' kill 301", "git commit -m 'kill 301'", "# kill 301", "ssh pi 'cd x; kill 301'",
    "ssh pi '\nkill 301\n'", "ssh pi <<'E'\nkill 301\nE", "killall -u tabby comfy", "kill $(pgrep -f 'foo>bar')",
    "kill $(pgrep -f 'foo >bar')",
    "cat > x.sh <<'EOF'\nkill 301\nEOF", "kill $PID", "kill %1", "kill", "kill 'x", "kill 999999", "kill 500",
])
def test_a_kill_that_ends_no_other_session_passes(cmd):
    assert ends(cmd) == []


def test_every_session_on_the_line_is_named_once():
    assert ends("kill 301; kill 300; kill 8616") == [300, 301]


@pytest.mark.parametrize("cmd", ["kill -9 -1", "kill -- -1", "kill -s KILL -1"])
def test_a_kill_of_everything_names_every_other_session(cmd):
    assert ends(cmd) == [300, 301]


def test_killall_of_a_whole_user_is_looked_up(session):
    assert sg.session_kills(f"killall -9 -u {os.getuid()}")
    assert sg.session_kills("killall -9 -u 4294967") == []


def test_without_a_process_table_nothing_is_said():
    assert sg.session_kills("kill 301", table={}, me=202) == []


def test_a_lookup_whose_program_is_missing_finds_nothing(monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    assert ends("pkill -f tabby") == ends("tmux kill-server") == []


@pytest.fixture
def session(tmp_path):
    """A real process called `claude` under a real shell: (the shell's PID, a word on its command line).
    The shell is left without its parent, or it would count as started by the session running this test."""
    fake, word = tmp_path / "claude", f"fake-session-{uuid.uuid4().hex}"
    shutil.copy(shutil.which("sleep"), fake)
    pid = int(subprocess.run(
        ["bash", "-c", 'setsid bash -c "$1" >/dev/null 2>&1 & echo $!', "-", f'"{fake}" 60; : {word}'],
        capture_output=True, text=True, check=True, timeout=20).stdout)
    try:
        end = time.monotonic() + 10
        while (pid, "claude") not in sg._processes().values():
            assert time.monotonic() < end, "the fake session never started"
            time.sleep(0.02)
        yield pid, word
    finally:
        os.killpg(pid, 9)


def run_hook(cmd, state, sid="s"):
    return subprocess.run(
        ["bash", str(HOOKS / "stall-guard.sh")], text=True, capture_output=True, timeout=30,
        input=json.dumps({"tool_name": "Bash", "session_id": sid, "tool_input": {"command": cmd}}),
        env={**os.environ, "STALL_GUARD_STATE": str(state), "STALL_GUARD_LOG": str(state / "log")})


def test_the_hook_stops_it_once_and_logs_it(tmp_path, session):
    shell, _ = session
    first = run_hook(f"kill {shell}", tmp_path)
    assert first.returncode == 2 and "1 other Claude session(s)" in first.stderr
    assert os.getcwd() in first.stderr                              # it says where that session works
    assert "rule=session-kill" in (tmp_path / "log").read_text()
    assert run_hook(f"kill -9 {shell}", tmp_path).returncode == 0   # told already
    assert run_hook("kill 999999999", tmp_path, "t").returncode == 0


def test_a_told_session_does_not_cover_another_one(tmp_path, monkeypatch):
    monkeypatch.setattr(sg, "STATE", tmp_path)
    monkeypatch.setattr(sg, "_processes", lambda: TABLE)

    def call(cmd):
        return sg.decide({"tool_name": "Bash", "session_id": "s", "tool_input": {"command": cmd}})

    assert call("kill 301")
    assert call("kill 301") == []
    assert call("kill 300")


@pytest.mark.parametrize("cmd", ["pkill -f {0}", "pkill -9 -f '{0}'", "kill $(pgrep -f {0})",
                                 "kill -9 $(pgrep -f {0} 2>/dev/null)"])
def test_a_name_is_looked_up(cmd, session):
    _, word = session
    assert sg.session_kills(cmd.format(word))
    assert sg.session_kills(cmd.format("no-such-" + word)) == []


@pytest.mark.parametrize("cmd", ["kill -- -{0}", "kill -TERM -- -{0}", "kill -9 -{0}"])
def test_a_process_group_is_looked_up(cmd, session):
    shell, _ = session          # setsid made it the leader of its own group
    assert sg.session_kills(cmd.format(shell))
    assert sg.session_kills("kill -9 -999999999") == []


@pytest.mark.skipif(not shutil.which("tmux"), reason="no tmux")
@pytest.mark.parametrize("kill", ["kill-server", "kill-session -t a", "kill-window -t a", "kill-pane -t a",
                                  "kill-session -a -t b", "kill-window -a -t a:1", "kill-pane -a -t a:0.1"])
def test_tmux_kills_are_looked_up(kill, tmp_path):
    fake, sock = tmp_path / "claude", tmp_path / "s"
    shutil.copy(shutil.which("sleep"), fake)
    tmux = ["tmux", "-f", "/dev/null", "-S", str(sock)]
    subprocess.run([*tmux, "new-session", "-d", "-s", "a", f"{fake} 60"], check=True, timeout=20)
    try:
        subprocess.run([*tmux, "new-session", "-d", "-s", "b", "sleep 60"], check=True, timeout=20)
        subprocess.run([*tmux, "new-window", "-d", "-t", "a:1", "sleep 60"], check=True, timeout=20)
        subprocess.run([*tmux, "split-window", "-d", "-t", "a:0", "sleep 60"], check=True, timeout=20)
        end = time.monotonic() + 10
        while not sg.session_kills(f"tmux -S {sock} {kill}"):
            assert time.monotonic() < end, f"{kill} was never seen"
            time.sleep(0.05)
        for spares_it in ("kill-session -t b", "kill-session -a -t a", "kill-window -t a:1", "kill-window -a -t a:0",
                          "kill-pane -t a:0.1", "kill-pane -a -t a:0.0", "kill-session -t nosuch"):
            assert sg.session_kills(f"tmux -S {sock} {spares_it}") == [], spares_it
    finally:
        subprocess.run([*tmux, "kill-server"], timeout=20)


@pytest.mark.skipif(not shutil.which("tmux"), reason="no tmux")
def test_kill_session_is_not_fooled_by_a_window_name(tmp_path):
    """tmux names a window after its program, so `-t b` matched the window "bash" of session a."""
    fake, sock = tmp_path / "claude", tmp_path / "s"
    shutil.copy(shutil.which("sleep"), fake)
    tmux = ["tmux", "-f", "/dev/null", "-S", str(sock)]

    def run(*args):
        return subprocess.run([*tmux, *args], check=True, timeout=20, capture_output=True, text=True).stdout.strip()

    def kills(target):
        return bool(sg.session_kills(f"tmux -S {sock} kill-session {target}"))

    try:
        run("new-session", "-d", "-s", "b", "-n", "a-window", "sleep 60")
        run("new-session", "-d", "-s", "a", "-n", "bash", f"{fake} 60")
        end = time.monotonic() + 10
        while not kills("-t a:"):
            assert time.monotonic() < end, "the session was never seen"
            time.sleep(0.05)
        for current in ("a", "b"):      # a bare name is looked for in the most recently used session first
            time.sleep(1.1)             # tmux compares whole seconds
            run("new-window", "-d", "-t", f"{current}:", "-n", "extra", "sleep 60")
            run("send-keys", "-t", f"{current}:", "x")
            pane, window = run("list-panes", "-t", "a:0", "-F", "#{pane_id} #{window_id}").split()
            for target in ("-t a", "-ta", "-t =a", "-t a:0", f"-t {pane}", f"-t {window}", "-a -t b"):
                assert kills(target), (current, target)
            for target in ("-t b", "-tb", "-t =b", "-t bas", "-a -t a"):
                assert not kills(target), (current, target)
    finally:
        subprocess.run([*tmux, "kill-server"], timeout=20)


def test_a_crash_in_the_lookup_leaves_the_other_rules_on(tmp_path, monkeypatch):
    monkeypatch.setattr(sg, "STATE", tmp_path)
    monkeypatch.setattr(sg, "session_kills", lambda cmd: 1 / 0)
    call = {"tool_name": "Bash", "session_id": "s", "tool_input": {"command": "pytest | tail -1 && git push"}}
    assert sg.decide(call)[0].startswith("masked-status")


@pytest.mark.skipif(not os.environ.get("CLAUDECODE"), reason="only inside a Claude Code session")
def test_a_real_session_is_still_called_claude():
    """The rule finds sessions by process name; if a release renames it, this says so."""
    assert "claude" in {name for _, name in sg._processes().values()}


@pytest.mark.parametrize("cmd", ["kill -9 'a' " * 9000, "then " * 12000 + "kill 1", "; kill 1" * 9000,
                                 "cat <<'E'\n" + "x\n" * 20000 + "E\nkill 1"], ids=["quotes", "then", "many", "heredoc"])
def test_it_is_quick_on_a_long_command(cmd):
    t = time.process_time()
    sg.session_kills(cmd[:sg.MAX_SCAN], table=TABLE, me=202)
    assert time.process_time() - t < 2
