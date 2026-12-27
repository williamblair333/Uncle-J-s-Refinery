"""The suite must not write fake calls into the logs that count real ones (2026-12-27: about 80 were in the live log)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOW = """
import importlib.util, sys
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
d = load("delegate_server", "scripts/delegate/server.py")
a = load("ask_local_server", "scripts/ask_local/server.py")
print(d.LOG_PATH, d.VERDICT_LOG_PATH, a._resolve_log_path())
print(d.QUOTA_PATH)
"""


def test_a_test_run_has_no_live_call_log():
    # A child process, because that is how the fake rows got in: it sees only the environment conftest leaves.
    out = subprocess.run([sys.executable, "-c", SHOW], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    logs, quota = out.stdout.splitlines()
    assert logs == "None None None", "delegate, verdict and ask_local logs: " + logs
    assert not Path(quota).is_relative_to(ROOT), "the live quota file: " + quota
