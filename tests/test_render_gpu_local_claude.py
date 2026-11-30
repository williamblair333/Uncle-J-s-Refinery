"""render_gpu refuses to park Heretic while a local-claude session runs."""
import importlib.util
import sys
from pathlib import Path
import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "render_gpu.py"
sys.path.insert(0, str(SCRIPT.parent))
_spec = importlib.util.spec_from_file_location("render_gpu", SCRIPT)
render_gpu = importlib.util.module_from_spec(_spec)
sys.modules["render_gpu"] = render_gpu
_spec.loader.exec_module(render_gpu)


class FakeHttp:
    """Records (method, url, body) and returns scripted (status, data)."""

    def __init__(self, routes=None, default=(0, None)):
        self.calls = []
        self.routes = routes or {}
        self.default = default

    def __call__(self, method, url, body=None, timeout=60):
        self.calls.append((method, url, body))
        if (method, url) in self.routes:
            handler = self.routes[(method, url)]
            if isinstance(handler, list):
                return handler.pop(0) if handler else self.default
            if callable(handler):
                return handler(method, url, body, timeout)
            return handler
        return self.default


# 1. local_claude_active: true with a fake proc tree, false when absent or other value, non-numeric dir ignored
def test_local_claude_active(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()

    # Active process directory
    p123 = proc / "123"
    p123.mkdir()
    (p123 / "environ").write_bytes(b"A=1\x00UNCLE_J_LOCAL_CLAUDE=1\x00")
    assert render_gpu.local_claude_active(proc_root=proc) is True

    # Absent entry
    (p123 / "environ").write_bytes(b"A=1\x00OTHER=1\x00")
    assert render_gpu.local_claude_active(proc_root=proc) is False

    # Another value (e.g. 0, 2)
    (p123 / "environ").write_bytes(b"A=1\x00UNCLE_J_LOCAL_CLAUDE=0\x00")
    assert render_gpu.local_claude_active(proc_root=proc) is False
    (p123 / "environ").write_bytes(b"A=1\x00UNCLE_J_LOCAL_CLAUDE=2\x00")
    assert render_gpu.local_claude_active(proc_root=proc) is False

    # Non-numeric directory is ignored even if containing the active entry
    p_non_numeric = proc / "self"
    p_non_numeric.mkdir()
    (p_non_numeric / "environ").write_bytes(b"UNCLE_J_LOCAL_CLAUDE=1\x00")
    assert render_gpu.local_claude_active(proc_root=proc) is False


# 2. lease() raises LocalClaudeActive, does not call docker stop, and leaves no parked marker
def test_lease_refuses_when_local_claude_active(monkeypatch, tmp_path):
    monkeypatch.setattr(render_gpu, "STATE", tmp_path)
    docker_calls = []
    monkeypatch.setattr(render_gpu, "docker", lambda *args: docker_calls.append(args))
    monkeypatch.setattr(render_gpu, "running", lambda name: True)
    monkeypatch.setattr(render_gpu, "local_claude_active", lambda *a, **k: True)
    monkeypatch.delenv("RENDER_GPU_FORCE", raising=False)

    with pytest.raises(render_gpu.LocalClaudeActive, match="Heretic is serving a local-claude session"):
        with render_gpu.lease():
            pass

    assert not any(args[0] == "stop" for args in docker_calls)
    assert not (tmp_path / render_gpu.HERETIC_PARKED).exists()


# 3. With RENDER_GPU_FORCE=1 the same setup parks (docker stop called)
def test_lease_forces_park_when_render_gpu_force_set(monkeypatch, tmp_path):
    monkeypatch.setattr(render_gpu, "STATE", tmp_path)
    docker_calls = []
    monkeypatch.setattr(render_gpu, "docker", lambda *args: docker_calls.append(args))
    monkeypatch.setattr(render_gpu, "running", lambda name: True)
    monkeypatch.setattr(render_gpu, "local_claude_active", lambda *a, **k: True)
    monkeypatch.setenv("RENDER_GPU_FORCE", "1")

    with render_gpu.lease():
        assert ("stop", render_gpu.HERETIC) in docker_calls
        assert (tmp_path / render_gpu.HERETIC_PARKED).exists()

    assert ("start", render_gpu.HERETIC) in docker_calls
    assert not (tmp_path / render_gpu.HERETIC_PARKED).exists()
