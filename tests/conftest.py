"""Shared test setup."""
import atexit
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

import pytest

# The real crontab is read-only for the whole test run. On 2026-12-05 a test built its subprocess environment
# before its fake crontab went on PATH, ran the real one, and rewrote a live cron line. From here on a stand-in
# sits first on PATH for every test: `crontab -l` passes through, and anything else fails loudly with exit 97.
# A test that needs to write a crontab puts its own fake earlier on PATH, as tests/test_rotate_state.py does.
_REAL_CRONTAB = shutil.which("crontab") or ""
_GUARD_DIR = Path(tempfile.mkdtemp(prefix="refinery-test-crontab-guard-"))
(_GUARD_DIR / "crontab").write_text(
    "#!/bin/sh\n"
    "# tests/conftest.py: tests may read the real crontab, never change it.\n"
    'if [ "$#" -eq 1 ] && [ "$1" = "-l" ]; then\n'
    f'  [ -n "{_REAL_CRONTAB}" ] && exec "{_REAL_CRONTAB}" -l\n'
    '  echo "no crontab for test guard" >&2; exit 1\n'
    "fi\n"
    'echo "BLOCKED by tests/conftest.py: a test tried to change the real crontab (crontab $*)." >&2\n'
    'echo "Put a fake crontab first on PATH before building the subprocess environment." >&2\n'
    "exit 97\n"
)
(_GUARD_DIR / "crontab").chmod(0o755)
os.environ["PATH"] = f"{_GUARD_DIR}{os.pathsep}{os.environ.get('PATH', '')}"
CRONTAB_GUARD = _GUARD_DIR / "crontab"


def pytest_unconfigure(config):
    shutil.rmtree(_GUARD_DIR, ignore_errors=True)


def _processes_in(folder):
    """Processes that work in, or were started with a path in, this folder. Not this one or those above it."""
    mine, pid = set(), os.getpid()
    while pid > 1:
        mine.add(pid)
        pid = int(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[1])
    found = {}
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if int(proc.name) in mine or proc.stat().st_uid != os.getuid():
                continue
            command = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
            if f"{folder}/" in f"{os.readlink(proc / 'cwd')}/ {command}":
                found[int(proc.name)] = command
        except OSError:  # it ended, or isn't ours to look at
            continue
    return found


# A test's chat server was still running after the test (2026-10-22) and held its port until someone killed it.
# A process that still works from this run's own temp folder two seconds after the last test fails the run.
# It isn't killed: the command names the test, and killing it would hide which one forgot. Linux only.
def pytest_sessionfinish(session):
    factory = getattr(session.config, "_tmp_path_factory", None)
    base = getattr(factory, "_basetemp", None)
    if base is None or not Path("/proc/self/stat").exists():
        return
    until = time.monotonic() + 2
    while (left := _processes_in(base)) and time.monotonic() < until:
        time.sleep(0.1)
    for pid, command in left.items():
        print(f"\nLEFT RUNNING by a test: {pid} {command[:300]}", file=sys.__stderr__)
    if left and session.exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def _deletable_tmp_path(tmp_path):
    # pytest can't delete a folder it may not write to, so a test that seals one left its files in /tmp for good.
    # On 2026-12-21 those leftovers helped use up every inode there. Listed first, so it runs after other clean-up.
    yield
    if not tmp_path.is_dir():
        return
    tmp_path.chmod(0o700)
    for folder, names, _ in os.walk(tmp_path):
        for name in names:
            path = os.path.join(folder, name)
            mode = os.lstat(path).st_mode
            if stat.S_ISDIR(mode) and mode & 0o700 != 0o700:
                os.chmod(path, 0o700)

# An agent session's settings.json points the hooks at its own log and state. Inherited here, every guard a test
# runs wrote its fake blocks into that live log, and the tests that read the log found nothing (q145, 2026-12-21:
# 22 failures, 312 fake lines). Dropped at import, before any module copies os.environ.
for _name in ("UJ_HOOK_LOG", "UJ_HOOK_STATE_DIR", "DELEGATE_LOG_FILE"):
    os.environ.pop(_name, None)
# The scout and gateway tests run the real code; its heartbeat must not land in the live folder.
os.environ["UJ_HEARTBEAT_DIR"] = "/nonexistent/uj-heartbeat"
# Calls to agy, Codex, Heretic and ask_local are counted from these logs; empty turns each off. A test of the
# logging itself sets the variable to a temp file (2026-12-27: about 80 fake calls were in the live log).
for _name in ("DELEGATE_LOG", "DELEGATE_VERDICT_LOG", "ASK_LOCAL_LOG"):
    os.environ[_name] = ""
os.environ["APPROVAL_GATE_LOG"] = os.devnull
# A fake "out of quota" in the live file makes real calls skip that model until it runs out.
_QUOTA_DIR = tempfile.TemporaryDirectory(prefix="uj-test-quota-")  # removed when pytest ends
os.environ["DELEGATE_QUOTA_FILE"] = os.path.join(_QUOTA_DIR.name, "agy-quota.json")


@pytest.fixture(autouse=True)
def _private_agy_pace(tmp_path, monkeypatch):
    # The delegate server paces real agy starts through one file that every session shares
    # (state/agy-pace.json). Tests get their own file and no gap, so they neither sleep nor use up
    # the live hourly cap. tests/test_delegate.py's pace fixture sets its own gap on top.
    monkeypatch.setenv("DELEGATE_PACE_FILE", str(tmp_path / "agy-pace.json"))
    monkeypatch.setenv("AGY_PACE_MIN_GAP_S", "0")


@pytest.fixture(autouse=True)
def _private_agy_logs(tmp_path_factory, monkeypatch):
    # A failed fake agy call copies "its" CLI log: without this, the newest real agy log on the host
    # lands in the repo's state/agy-logs and in the result (11-30). Tests that check the copy set
    # their own folders on top. A separate temp dir: tests that check tmp_path stays empty exist.
    logs = tmp_path_factory.mktemp("agy-logs")
    (logs / "src").mkdir()
    monkeypatch.setenv("DELEGATE_AGY_LOG_SRC", str(logs / "src"))
    monkeypatch.setenv("DELEGATE_AGY_LOG_DIR", str(logs / "copies"))
    yield
    shutil.rmtree(logs, ignore_errors=True)     # the retention policy only covers tmp_path


# render_gpu reads this once, at import. Without it a render on the host answered "the GPU is busy" to the
# ask_local and local_chat tests: 19 failed while a video job ran on 2026-12-30.
_gpu_state = tempfile.mkdtemp(prefix="render-gpu-state-")
os.environ["UNCLE_J_RENDER_GPU_STATE"] = _gpu_state
atexit.register(shutil.rmtree, _gpu_state, ignore_errors=True)


# Modules whose GPU tests assume no freeplay game session is open on the host.
_FREEPLAY_BLIND = {"test_comfy", "test_gpu_watch", "test_render_gpu_local_claude"}


@pytest.fixture(autouse=True)
def _ignore_host_freeplay(request, monkeypatch):
    # An open `freeplay` session on the host makes render_gpu.restore() leave Heretic parked on purpose,
    # so these tests failed locally but passed in CI (2026-12-05: a session open since 12-01 broke 10).
    # Tests that exercise the game-session path (test_render_gpu.py, test_heretic_sh.py) set or clear
    # FREEPLAY_IGNORE themselves; a test here can still delenv it on top.
    if request.module.__name__.rsplit(".", 1)[-1] in _FREEPLAY_BLIND:
        monkeypatch.setenv("FREEPLAY_IGNORE", "1")
