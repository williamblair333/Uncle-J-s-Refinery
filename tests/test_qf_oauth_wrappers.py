"""q131 + the OAuth wiring (12-19), for all three William-run wrappers: ~/qfmc, ~/qfbg, ~/qfx3.

Each wrapper is built for real (make_*.py, git, bash) from a throwaway checkout whose script is a stub that prints
what it was given. Red check: a fake `id`, `sudo`, `tee`, `date`, `mkdir`, `git` and `python3` sit first on PATH, as
an agent running as bill could put them in ~/.local/bin, and none of them may run. The stub must see the fixed PATH,
no loader hooks, the desktop variables the browser sign-in needs, and oauth_login.py + the client_id among the
verified bytes. Limit: bash itself sources BASH_ENV before the wrapper's first line, so that one can only be kept
from the children.
"""
from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "qf_bg"))
sys.path.insert(0, str(ROOT / "scripts" / "qf_x3"))
import make_qfbg  # noqa: E402
import make_qfx3  # noqa: E402
from scripts.qf_merge import make_qfmc  # noqa: E402

TOOLS = {
    "qfmc": (make_qfmc.MANIFEST_FILES, "scripts/qf_merge/qfmc.py", "scripts/qf_merge/qfmc-wrapper.sh",
             "scripts/qf_merge/make_qfmc.py", ["check"]),
    "qfbg": (make_qfbg.MANIFEST_FILES, make_qfbg.SCRIPT, make_qfbg.TEMPLATE, "scripts/qf_bg/make_qfbg.py",
             ["bill/r", "7", "--head", "a" * 40]),
    "qfx3": (make_qfx3.MANIFEST_FILES, make_qfx3.SCRIPT, make_qfx3.TEMPLATE, "scripts/qf_x3/make_qfx3.py", ["check"]),
}
STUB = b'''import json, os
print("STUB " + json.dumps({"pinned": sorted(PINNED), "env": {k: os.environ.get(k) for k in (
    "PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "BASH_ENV", "ENV", "PYTHONPATH", "PYTHONSTARTUP",
    "PYTHONHOME", "DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")}}))
'''
FAKES = ("id", "sudo", "tee", "date", "mkdir", "git", "python3", "su", "xdg-open")


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _built(tool, tmp_path):
    manifest, script, template, maker, _ = TOOLS[tool]
    repo = tmp_path / "repo"
    for rel in set(manifest) | {template, maker, "scripts/qf_merge/make_qfmc.py"}:
        dest = repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(STUB if rel == script else (ROOT / rel).read_bytes())
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    out = subprocess.run([sys.executable, maker], cwd=repo, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    text = out.stdout
    line = "[[ $(/usr/bin/id -un) == bill ]] || exit 1"
    assert line in text, "the user check runs the real id by absolute path"
    text = text.replace(line, f"[[ $(/usr/bin/id -un) == {getpass.getuser()} ]] || exit 1", 1)
    text = text.replace("log=/home/bill/.local/state/quality-framework/william-run.log",
                        f"log={tmp_path}/state/run.log", 1)
    wrapper = tmp_path / tool
    wrapper.write_text(text)
    return wrapper


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_manifest_pins_oauth_login_and_the_client_id(tool):
    assert {"scripts/qf_merge/oauth_login.py", "config/qf-oauth-client.txt"} <= set(TOOLS[tool][0])


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_fake_binaries_first_on_path_never_run(tool, tmp_path):
    fakes = tmp_path / "home-local-bin"
    fakes.mkdir()
    marker = tmp_path / "fake-ran"
    for name in FAKES:
        path = fakes / name
        path.write_text(f"#!/bin/sh\necho {name} >> {marker}\necho bill\nexit 0\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    wrapper = _built(tool, tmp_path)
    env = dict(os.environ, PATH=f"{fakes}:{os.environ['PATH']}", LD_PRELOAD="", LD_LIBRARY_PATH=str(fakes),
               LD_AUDIT="", ENV=str(fakes / "env.sh"), PYTHONPATH=str(fakes), PYTHONSTARTUP=str(fakes / "s.py"),
               PYTHONHOME=str(fakes), DISPLAY=":7", WAYLAND_DISPLAY="wayland-7",
               DBUS_SESSION_BUS_ADDRESS="unix:path=/tmp/x", XDG_RUNTIME_DIR="/run/user/7")
    res = subprocess.run(["/bin/bash", str(wrapper), *TOOLS[tool][4]], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert not marker.exists(), "a fake ran: " + (marker.read_text() if marker.exists() else "")
    seen = json.loads(next(line for line in res.stdout.splitlines() if line.startswith("STUB "))[5:])
    assert seen["env"]["PATH"] == "/usr/sbin:/usr/bin:/sbin:/bin"
    for name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "ENV", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME"):
        assert seen["env"][name] is None, name
    assert (seen["env"]["DISPLAY"], seen["env"]["WAYLAND_DISPLAY"], seen["env"]["DBUS_SESSION_BUS_ADDRESS"],
            seen["env"]["XDG_RUNTIME_DIR"]) == (":7", "wayland-7", "unix:path=/tmp/x", "/run/user/7"), \
        "the browser sign-in needs the desktop session"
    assert "scripts/qf_merge/oauth_login.py" in seen["pinned"] and "config/qf-oauth-client.txt" in seen["pinned"]
    assert f"=== DONE {tool.upper()} rc=0 (ok)" in res.stdout


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_a_changed_oauth_file_is_refused_before_any_code_runs(tool, tmp_path):
    wrapper = _built(tool, tmp_path)
    target = tmp_path / "repo" / "scripts/qf_merge/oauth_login.py"
    target.write_bytes(target.read_bytes() + b"\nSTOLEN = True\n")
    res = subprocess.run(["/bin/bash", str(wrapper), *TOOLS[tool][4]], capture_output=True, text=True)
    assert res.returncode != 0 and "checkout mismatch" in res.stdout and "STUB" not in res.stdout


def test_xdg_open_is_called_by_absolute_path():
    import scripts.qf_merge.oauth_login as ol
    assert ol.XDG_OPEN == "/usr/bin/xdg-open"
