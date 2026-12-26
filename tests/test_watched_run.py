"""scripts/watched-run.sh: log, exit code and waiting for a command William runs himself."""
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "watched-run.sh"


@pytest.fixture
def box(tmp_path):
    env = {**os.environ, "WATCHED_RUN_DIR": str(tmp_path / "wr")}

    class Box:
        dir = tmp_path / "wr"

        @staticmethod
        def run(*args, **kw):
            return subprocess.run(["bash", str(SCRIPT), *args], env=env, text=True, timeout=30,
                                  stdin=subprocess.DEVNULL, capture_output=True, **kw)

        @staticmethod
        def start(*args):
            return subprocess.Popen(["bash", str(SCRIPT), *args], env=env, text=True, start_new_session=True,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return Box


def until(check, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def is_waiting(waiter):
    """It sleeps only after noting its start time and looking at the run once; under load that takes seconds."""
    return until(lambda: subprocess.run(["pgrep", "-x", "-P", str(waiter.pid), "sleep"],
                                        stdout=subprocess.DEVNULL).returncode == 0)


def test_success_is_logged_shown_and_returned(box):
    r = box.run("run", "job", "echo", "hello there")
    assert r.returncode == 0 and "hello there" in r.stdout
    assert "hello there" in (box.dir / "job.log").read_text()
    assert (box.dir / "job.rc").read_text().split()[0] == "0"


def test_failure_keeps_the_commands_own_exit_code(box):
    assert box.run("run", "job", "bash", "-c", "echo oops >&2; exit 7").returncode == 7
    assert (box.dir / "job.rc").read_text().split()[0] == "7"
    assert "oops" in (box.dir / "job.log").read_text()


def test_arguments_arrive_unchanged(box):
    r = box.run("run", "job", "printf", "[%s]", "a b", "$HOME", "it's", "*", "")
    assert "[a b][$HOME][it's][*][]" in r.stdout


def test_the_command_gets_a_terminal(box):
    assert box.run("run", "job", "test", "-t", "1").returncode == 0


def test_files_are_private(box):
    box.run("run", "job", "true")
    assert box.dir.stat().st_mode & 0o077 == 0
    assert all(p.stat().st_mode & 0o077 == 0 for p in box.dir.iterdir())


@pytest.mark.parametrize("bad", ["../x", "a/b", "", ".hidden", "a b"])
def test_bad_id_is_refused(box, bad):
    assert box.run("run", bad, "true").returncode == 2


def test_no_command_is_refused(box):
    assert box.run("run", "job").returncode == 2
    assert box.run().returncode == 2


def test_same_id_twice_at_once_is_refused(box):
    first = box.start("run", "job", "sleep", "3")
    assert until(lambda: (box.dir / "job.log").exists())
    time.sleep(0.3)
    second = box.run("run", "job", "echo", "second")
    assert second.returncode == 3 and "second" not in (box.dir / "job.log").read_text()
    assert first.wait(timeout=10) == 0


def test_wait_ignores_an_old_result_and_reports_the_new_one(box):
    box.run("run", "job", "bash", "-c", "exit 5")
    time.sleep(1.1)
    waiter = box.start("wait", "job", "--timeout", "15")
    assert is_waiting(waiter)
    box.run("run", "job", "echo", "fresh")
    out, _ = waiter.communicate(timeout=10)
    assert waiter.returncode == 0 and "fresh" in out and "rc=0" in out


def test_wait_last_takes_a_finished_result(box):
    box.run("run", "job", "bash", "-c", "echo broke; exit 5")
    r = box.run("wait", "job", "--last", "--timeout", "5")
    assert r.returncode == 1 and "rc=5" in r.stdout and "broke" in r.stdout


def test_wait_times_out(box):
    r = box.run("wait", "job", "--timeout", "1")
    assert r.returncode == 124


def test_closing_the_terminal_still_leaves_a_result(box):
    p = box.start("run", "job", "sleep", "20")
    assert until(lambda: (box.dir / "job.log").exists())
    time.sleep(0.5)
    os.killpg(p.pid, signal.SIGHUP)
    p.wait(timeout=10)
    assert until(lambda: (box.dir / "job.rc").exists())
    assert (box.dir / "job.rc").read_text().split()[0] != "0"


def test_wait_notices_a_killed_run(box):
    p = box.start("run", "job", "sleep", "20")
    assert until(lambda: (box.dir / "job.log").exists())
    waiter = box.start("wait", "job", "--timeout", "15")
    assert is_waiting(waiter)
    time.sleep(0.6)
    assert waiter.poll() is None, "a run still going was reported as over"
    os.killpg(p.pid, signal.SIGKILL)
    p.wait(timeout=10)
    out, _ = waiter.communicate(timeout=12)
    assert waiter.returncode == 1 and "no exit code" in out
