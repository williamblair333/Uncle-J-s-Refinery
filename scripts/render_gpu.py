"""Coordinate Heretic parking, startup and recovery on the GPU host."""
import contextlib
import fcntl
import os
import shutil
import subprocess
import sys
from pathlib import Path

STATE = Path(os.environ.get("UNCLE_J_RENDER_GPU_STATE") or (
    Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    / "uncle-j/render-gpu"
)).expanduser()
HERETIC = "llama-heretic"
COMFY_PENDING = "render-gpu-comfy-pending"
HERETIC_PARKED = "render-gpu-heretic-parked"


class GPUError(RuntimeError):
    pass


class RenderActive(GPUError):
    pass


class LocalClaudeActive(GPUError):
    pass


def local_claude_active(proc_root=Path("/proc")) -> bool:
    """True while a `just local-claude` session runs (its launcher sets UNCLE_J_LOCAL_CLAUDE=1).

    Parking Heretic under that session kills its turn and throws away the prompt cache, which
    costs minutes to rebuild. Saving slots to disk didn't help (tested 2026-11-30: 7,075 tokens
    restored, 0 reused), probably because Qwen3.6 is a hybrid model and a restored slot can't
    be rewound to a shared prefix.
    """
    try:
        entries = list(Path(proc_root).iterdir())
    except OSError:
        return False
    for p in entries:
        if not p.name.isdigit():
            continue
        try:
            if b"UNCLE_J_LOCAL_CLAUDE=1" in (p / "environ").read_bytes().split(b"\0"):
                return True
        except OSError:
            continue
    return False


def docker(*args):
    try:
        return subprocess.run(["docker", *args], check=True, capture_output=True,
                              text=True, timeout=120).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise GPUError(f"docker {' '.join(args)} failed: {exc}") from exc


def running(name):
    return bool(docker("ps", "--filter", f"name=^/?{name}$", "--format", "{{.Names}}"))


def _held():
    try:
        with (STATE / "render-gpu.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


def busy():
    """Check the lease without waiting or creating state in request processes."""
    try:
        with (STATE / "render-gpu-transition.lock").open("rb") as mutex:
            fcntl.flock(mutex, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return _held()
    except BlockingIOError:
        return True
    except FileNotFoundError:
        return False


def busy_error():
    return {"error": "gpu_busy_render", "detail": "Heretic shares the GPU with ComfyUI. Retry after the render."}


@contextlib.contextmanager
def transition():
    if not STATE.is_dir():
        missing = []
        path = STATE
        while not path.exists():
            missing.append(path)
            path = path.parent
        for path in reversed(missing):
            path.mkdir(exist_ok=True)
            _sync_directory(path.parent)
    with (STATE / "render-gpu-transition.lock").open("a") as mutex:
        fcntl.flock(mutex, fcntl.LOCK_EX)
        yield mutex


def require_idle():
    if _held():
        raise RenderActive(busy_error()["detail"])


@contextlib.contextmanager
def heretic_start():
    """Keep new renders out until the start command finishes."""
    with transition() as mutex:
        require_idle()
        clear_interrupted_render()
        yield mutex


def _sync_directory(path):
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def mark(name):
    with (STATE / name).open("ab") as marker:
        os.fsync(marker.fileno())
    _sync_directory(STATE)


def clear_parked_marker():
    parked = STATE / HERETIC_PARKED
    if parked.exists():
        parked.unlink()
        _sync_directory(STATE)


def clear_interrupted_render():
    dirty = STATE / COMFY_PENDING
    if dirty.exists():
        if running("comfyui"):
            # The queued prompt can outlive its Python client, holding the GPU.
            docker("stop", "comfyui")
        dirty.unlink()


def game_session_open() -> bool:
    """True while a freeplay game session is open (`freeplay active` exits 0).

    The session stopped GPU services on purpose; restarting Heretic would load ~9 GB onto the
    card mid-game. FREEPLAY_IGNORE=1 overrides, as in heretic.sh and comfy.sh.
    """
    if os.environ.get("FREEPLAY_IGNORE") or not shutil.which("freeplay"):
        return False
    try:
        return subprocess.run(["freeplay", "active"], capture_output=True,
                              timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def restore():
    clear_interrupted_render()
    parked = STATE / HERETIC_PARKED
    if parked.exists() and game_session_open():
        # Keep the marker: the restart happens on the first restore after the session ends.
        print("render_gpu: a game session is open; leaving Heretic parked", file=sys.stderr)
        return False
    if parked.exists():
        docker("start", HERETIC)
        clear_parked_marker()
        return True
    return False


def recover():
    if not any((STATE / name).exists() for name in
               (HERETIC_PARKED, COMFY_PENDING)):
        return False
    with transition():
        if not _held():
            return restore()
    return False


@contextlib.contextmanager
def lease():
    """Park before the queue and keep a shared lease until each job exits.

    The transition lock serializes stop/start with new arrivals and healthcheck.
    The kernel drops a crashed process's lease, leaving its recovery markers.
    """
    lock = None
    try:
        with transition():
            first = not _held()
            lock = (STATE / "render-gpu.lock").open("a")
            fcntl.flock(lock, fcntl.LOCK_SH)
            if first:
                clear_interrupted_render()
            if running(HERETIC):
                if local_claude_active() and os.environ.get("RENDER_GPU_FORCE") != "1":
                    raise LocalClaudeActive(
                        "Heretic is serving a local-claude session; retry when it ends, "
                        "or set RENDER_GPU_FORCE=1 to park it anyway")
                mark(HERETIC_PARKED)
                docker("stop", HERETIC)
        yield
    finally:
        if lock is not None:
            with transition():
                lock.close()
                if not _held():
                    restore()


def main(argv):
    try:
        if argv == ["require-idle"]:
            with transition():
                require_idle()
            return 0
        if len(argv) > 1 and argv[0] == "start":
            with heretic_start() as mutex:
                rc = subprocess.run(argv[1:], pass_fds=(mutex.fileno(),)).returncode
                if rc == 0:
                    clear_parked_marker()
                return rc
        if argv:
            print("usage: render_gpu.py [require-idle | start COMMAND ...]", file=sys.stderr)
            return 2
        if recover():
            print("restarted llama-heretic after an interrupted render")
        elif busy():
            print("render active")
    except (GPUError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
