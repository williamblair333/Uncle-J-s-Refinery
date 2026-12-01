"""Game-session guards: comfy.sh and render_gpu.restore() leave the GPU alone while
`freeplay active` says a session is open (same rule as scripts/heretic.sh).

Stubs on PATH record their argv, so no container is touched.
"""
import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
COMFY = _REPO / "scripts" / "comfy.sh"


def _bin(tmp_path, freeplay_rc):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    for name in ("docker", "dcup"):
        stub = bin_dir / name
        stub.write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> {log}\n')
        stub.chmod(0o755)
    if freeplay_rc is not None:
        stub = bin_dir / "freeplay"
        stub.write_text(f"#!/usr/bin/env bash\n[[ $1 == active ]] && exit {freeplay_rc}\nexit 2\n")
        stub.chmod(0o755)
    return bin_dir, log


def _comfy(tmp_path, args, freeplay_rc, extra_env=None):
    bin_dir, log = _bin(tmp_path, freeplay_rc)
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "COMFY_OUTPUTS": str(tmp_path / "out"),
           "DCUP_FALLBACK": str(tmp_path / "no-dcup"), **(extra_env or {})}
    env.pop("FREEPLAY_IGNORE", None) if not extra_env else None
    r = subprocess.run(["bash", str(COMFY), *args], env=env, capture_output=True, text=True)
    calls = log.read_text().splitlines() if log.exists() else []
    return r, calls


@pytest.mark.parametrize("args", [["up", "-d"], ["start"], ["restart"]])
def test_comfy_refuses_to_start_during_a_game(tmp_path, args):
    r, calls = _comfy(tmp_path, args, freeplay_rc=0)
    assert r.returncode == 1
    assert calls == []
    assert "freeplay restore" in r.stderr


def test_comfy_starts_without_a_session(tmp_path):
    r, calls = _comfy(tmp_path, ["up", "-d"], freeplay_rc=1)
    assert r.returncode == 0
    assert calls and calls[0].startswith("dcup up -f")


def test_comfy_starts_when_freeplay_is_not_installed(tmp_path):
    r, calls = _comfy(tmp_path, ["up", "-d"], freeplay_rc=None)
    assert r.returncode == 0 and calls


def test_comfy_override_starts_during_a_game(tmp_path):
    r, calls = _comfy(tmp_path, ["up", "-d"], freeplay_rc=0, extra_env={"FREEPLAY_IGNORE": "1"})
    assert r.returncode == 0 and calls


def test_comfy_logs_and_down_never_blocked(tmp_path):
    for args in (["logs"], ["down"]):
        r, _ = _comfy(tmp_path, args, freeplay_rc=0)
        assert r.returncode == 0


def _render_gpu(tmp_path, monkeypatch, freeplay_rc):
    bin_dir, _ = _bin(tmp_path, freeplay_rc)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.delenv("FREEPLAY_IGNORE", raising=False)
    monkeypatch.setenv("UNCLE_J_RENDER_GPU_STATE", str(tmp_path / "state"))
    spec = importlib.util.spec_from_file_location("render_gpu_t", _REPO / "scripts" / "render_gpu.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.STATE.mkdir(parents=True, exist_ok=True)
    (mod.STATE / mod.HERETIC_PARKED).write_text("parked")
    started = []
    monkeypatch.setattr(mod, "docker", lambda *a: started.append(a) or "")
    monkeypatch.setattr(mod, "clear_interrupted_render", lambda: None)
    return mod, started


def test_restore_leaves_heretic_parked_during_a_game(tmp_path, monkeypatch):
    mod, started = _render_gpu(tmp_path, monkeypatch, freeplay_rc=0)
    assert mod.restore() is False
    assert started == []
    assert (mod.STATE / mod.HERETIC_PARKED).exists()


def test_restore_starts_heretic_without_a_session(tmp_path, monkeypatch):
    mod, started = _render_gpu(tmp_path, monkeypatch, freeplay_rc=1)
    assert mod.restore() is True
    assert started == [("start", mod.HERETIC)]
