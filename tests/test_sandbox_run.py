"""sandbox-run: what an agent's code can and can't reach."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests._bwrap import bwrap_unusable_reason

SCRIPT = Path(__file__).resolve().parent.parent / "features" / "antigravity" / "sandbox-run"
pytestmark = pytest.mark.skipif(bwrap_unusable_reason() is not None, reason=str(bwrap_unusable_reason()))


def run(cwd, *cmd):
    return subprocess.run(["bash", str(SCRIPT), *cmd], cwd=cwd, capture_output=True, text=True, timeout=60)


def test_no_network(tmp_path):
    out = run(tmp_path, "cat", "/proc/net/route")
    assert out.returncode == 0 and len(out.stdout.strip().splitlines()) == 1  # the header only


def test_home_is_empty_but_for_uv(tmp_path):
    out = run(tmp_path, "ls", "-A", str(Path.home()))
    assert set(out.stdout.split()) <= {".local", ".cache"}


def test_only_the_current_directory_is_writable(tmp_path):
    assert run(tmp_path, "touch", "made").returncode == 0 and (tmp_path / "made").exists()
    assert run(tmp_path, "touch", str(Path.home() / "x")).returncode == 0  # tmpfs: gone afterwards
    assert not (Path.home() / "x").exists()
    assert run(tmp_path, "touch", "/usr/x").returncode != 0


def test_refuses_home_as_the_writable_directory():
    assert run(Path.home(), "true").returncode == 2


def test_exit_code_passes_through(tmp_path):
    assert run(tmp_path, "sh", "-c", "exit 7").returncode == 7


def _fake_home(tmp_path, layout):
    """A HOME whose only uv is a stub, installed standalone or as a pipx-style venv."""
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".local" / "state").mkdir()
    (home / ".local" / "state" / "secret.log").write_text("TOPSECRET")
    if layout == "standalone":
        uv = home / ".local" / "bin" / "uv"
    else:
        uv = home / ".local" / "share" / "pipx" / "venvs" / "uv" / "bin" / "uv"
        uv.parent.mkdir(parents=True)
        (home / ".local" / "bin" / "uv").symlink_to(uv)
    uv.write_text("#!/bin/sh\necho stub-uv\n")
    uv.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    return home, work


# tc-vmh-01 2026-12-19: uv is a plain file at ~/.local/bin/uv; sandbox-run symlinked onto it
# (bwrap: "destination exists and is not a symlink") and bound all of ~/.local as uv's tool dir.
@pytest.mark.parametrize("layout", ["standalone", "pipx"])
def test_uv_runs_and_local_state_stays_hidden(tmp_path, layout):
    home, work = _fake_home(tmp_path, layout)
    env = {**os.environ, "HOME": str(home), "PATH": "/usr/bin:/bin"}
    out = subprocess.run(["bash", str(SCRIPT), "sh", "-c",
                          f"uv; cat {home}/.local/state/secret.log 2>/dev/null; echo done"],
                         cwd=work, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "stub-uv" in out.stdout and "done" in out.stdout
    assert "TOPSECRET" not in out.stdout


SHIMS = SCRIPT.parent / "shims"


def shim(cwd, *cmd):
    import os
    env = {**os.environ, "PATH": f"{SHIMS}:{SCRIPT.parent}:{os.environ['PATH']}"}
    return subprocess.run(list(cmd), cwd=cwd, env=env, capture_output=True, text=True, timeout=60)


def test_a_habitual_python3_runs_sandboxed(tmp_path):
    # agy's PATH has the shims first: `python3` is the real one inside sandbox-run
    code = "import socket\ntry:\n socket.create_connection(('1.1.1.1', 53), 2); print('net')\nexcept OSError: print('offline')"
    out = shim(tmp_path, "python3", "-c", code)
    assert out.returncode == 0 and out.stdout.strip() == "offline"


def test_every_shim_name_is_allowed_and_links_to_the_one_shim():
    import json
    allow = json.loads((SCRIPT.parent / "permissions.json").read_text())["allow"]
    names = [p.name for p in SHIMS.iterdir() if p.name not in ("_shim", "local-health", "sandbox-run")]
    assert names and all(f"command({n})" in allow for n in names)
    assert all((SHIMS / n).resolve() == (SHIMS / "_shim").resolve() for n in names)
    # sandbox-run sits in shims/ so a jail that mounts only shims/ still finds the real script
    assert "command(sandbox-run)" in allow
    assert (SHIMS / "sandbox-run").resolve() == SCRIPT.resolve()
    assert "command(local-health)" in allow
    assert (SHIMS / "local-health").is_file()
    assert os.access(SHIMS / "local-health", os.X_OK)


def test_sandbox_run_exports_sandbox_run(tmp_path):
    out = run(tmp_path, "sh", "-c", "echo $SANDBOX_RUN")
    assert out.returncode == 0 and out.stdout.strip() == "1"


def test_shim_passthrough_when_marker_present(tmp_path):
    # Inside sandbox-run, the unforgeable /run/sandbox-run-inside marker exists.
    # The shim must pass through directly without re-invoking sandbox-run.
    out = run(tmp_path, "sh", "-c", f"PATH={SHIMS}:$PATH python3 -c 'import os; print(os.environ.get(\"SANDBOX_RUN\"))'")
    assert out.returncode == 0 and out.stdout.strip() == "1"


def test_shim_sandboxes_when_sandbox_run_set_without_marker(tmp_path):
    # When SANDBOX_RUN=1 is faked in env on the host without the marker,
    # the shim must not trust it and must still route through sandbox-run.
    env = {**os.environ, "PATH": f"{SHIMS}:{SCRIPT.parent}:{os.environ['PATH']}", "SANDBOX_RUN": "1"}
    code = "import os; print(os.path.isdir('/run/sandbox-run-inside'))"
    out = subprocess.run(["python3", "-c", code],
                         cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == "True"


def test_local_health_rejects_unknown_argument_and_urls(tmp_path):
    lh = SHIMS / "local-health"
    # Unknown argument
    assert subprocess.run([str(lh), "unknown"], capture_output=True).returncode == 2
    # Reject URLs
    assert subprocess.run([str(lh), "http://127.0.0.1:8090/health"], capture_output=True).returncode == 2
    assert subprocess.run([str(lh), "https://example.com"], capture_output=True).returncode == 2
    assert subprocess.run([str(lh), "ftp://127.0.0.1"], capture_output=True).returncode == 2
    # Reject extra arguments
    assert subprocess.run([str(lh), "heretic", "chat"], capture_output=True).returncode == 2


def test_local_health_output_format(tmp_path):
    lh = SHIMS / "local-health"
    out = subprocess.run([str(lh), "heretic"], capture_output=True, text=True)
    assert out.returncode == 0
    parts = out.stdout.strip().split()
    assert len(parts) == 3
    assert parts[0] == "heretic"
    assert parts[1] in ("up", "down")
    assert parts[2].isdigit()


def test_local_health_down_service_prints_exact_000(tmp_path):
    lh = SHIMS / "local-health"
    out = subprocess.run([str(lh), "all"], capture_output=True, text=True)
    assert out.returncode == 0
    lines = [line.split() for line in out.stdout.strip().splitlines()]
    down_lines = [parts for parts in lines if parts[1] == "down"]
    # At least one service is down in test environment
    for parts in down_lines:
        assert parts[2] == "000"
