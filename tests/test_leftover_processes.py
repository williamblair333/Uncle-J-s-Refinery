"""tests/conftest.py fails a run whose tests leave a process behind (2026-10-22: a test's chat server kept its port)."""
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

CONFTEST = Path(__file__).resolve().parent / "conftest.py"
pytestmark = pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")


def run(tmp_path, body):
    """A pytest run of its own, with the real conftest, over one test with this body."""
    (tmp_path / "t").mkdir()
    shutil.copy(CONFTEST, tmp_path / "t/conftest.py")
    (tmp_path / "t/test_x.py").write_text(f"import subprocess\n\ndef test_x(tmp_path):\n    {body}\n")
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={tmp_path}/base", "t"],
                         cwd=tmp_path, capture_output=True, text=True, timeout=60)
    left = [line.split(": ", 1)[1] for line in out.stderr.splitlines() if line.startswith("LEFT RUNNING")]
    for line in left:
        os.kill(int(line.split()[0]), signal.SIGKILL)
    return out.returncode, left, out.stdout


QUIET = "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL"


@pytest.mark.parametrize("start", [
    f"subprocess.Popen(['sleep', '60'], cwd=tmp_path, {QUIET})",
    f"subprocess.Popen(['sleep', '60'], cwd=tmp_path, start_new_session=True, {QUIET})",
    f"subprocess.Popen(['tail', '-f', '/dev/null', str(tmp_path / 'none')], {QUIET})",
    f"subprocess.run(['sh', '-c', 'sleep 60 &'], cwd=tmp_path, {QUIET})",
])
def test_a_process_left_running_fails_the_run_and_is_named(tmp_path, start):
    code, left, out = run(tmp_path, start)
    assert "1 passed" in out
    assert code == 1 and len(left) == 1 and ("sleep 60" in left[0] or "tail -f" in left[0]), (code, left)


@pytest.mark.parametrize("start", [
    "pass",
    f"p = subprocess.Popen(['sleep', '60'], cwd=tmp_path, {QUIET}); p.kill(); p.wait()",
    f"subprocess.Popen(['sleep', '0.5'], cwd=tmp_path, {QUIET})",
])
def test_a_run_that_cleans_up_passes(tmp_path, start):
    assert run(tmp_path, start)[:2] == (0, [])


def test_a_failing_run_keeps_its_own_result(tmp_path):
    code, left, out = run(tmp_path, f"subprocess.Popen(['sleep', '60'], cwd=tmp_path, {QUIET}); assert False")
    assert code == 1 and "1 failed" in out and len(left) == 1
