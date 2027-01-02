"""scripts/gpu_watch.py: GPU containers that lost the GPU, and models running on CPU.

On 2026-11-24 the host Ollama lost the GPU (NVIDIA toolkit + systemctl daemon-reload),
ran a 9B on CPU beside Heretic and a VM, and dma64 froze. These tests drive the checker
with a fake command runner, so no docker or GPU is needed.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "gpu_watch.py"
sys.path.insert(0, str(SCRIPT.parent))
spec = importlib.util.spec_from_file_location("gpu_watch", SCRIPT)
gw = importlib.util.module_from_spec(spec)
sys.modules["gpu_watch"] = gw  # dataclasses resolve the module by name
spec.loader.exec_module(gw)

GPU_LINE = "GPU 0: NVIDIA GeForce RTX 3060 (UUID: GPU-x)"
CDI = json.dumps([{"Driver": "cdi", "DeviceIDs": ["nvidia.com/gpu=all"], "Capabilities": [["gpu"]]}])
OLD = json.dumps([{"Driver": "nvidia", "Count": -1, "Capabilities": [["gpu"]]}])
def ollama_table(*rows):
    """Lay rows out the way `ollama ps` does: each column padded to its widest cell + 4."""
    table = [("NAME", "ID", "SIZE", "PROCESSOR", "CONTEXT", "UNTIL"), *rows]
    widths = [max(len(r[i]) for r in table) + 4 for i in range(5)]
    return "".join("".join(c.ljust(w) for c, w in zip(r[:5], widths)) + r[5] + "\n" for r in table)


ROW = ("qwen3.5:9b", "6488c96fa5fa", "6.0 GB", "100% GPU", "16384", "9 minutes from now")
OLLAMA_GPU = ollama_table(ROW)
OLLAMA_CPU = ollama_table(ROW[:3] + ("100% CPU",) + ROW[4:])
OLLAMA_MIXED = ollama_table(ROW[:3] + ("37%/63% CPU/GPU",) + ROW[4:])
OLLAMA_EMPTY = ollama_table()


NO_BINARY = (127, "[Errno 2] No such file or directory: 'nvidia-smi'")  # run_cmd's OSError


def runner(containers, host_gpu=True, ollama_ps=OLLAMA_EMPTY, docker_up=True, host_smi=None,
           ollama_rc=0):
    """containers: {name: (device_requests_json, nvidia_smi_output_or_None)}."""
    def run(cmd):
        if cmd[:2] == ["nvidia-smi", "-L"]:
            if host_smi is not None:
                return host_smi
            return (0, GPU_LINE) if host_gpu else NO_BINARY
        if cmd[:2] == ["docker", "ps"]:
            return (0, "\n".join(containers)) if docker_up else (1, "Cannot connect")
        if cmd[:2] == ["docker", "inspect"]:
            return 0, containers[cmd[-1]][0]
        if cmd[:2] == ["docker", "exec"] and cmd[3:5] == ["nvidia-smi", "-L"]:
            out = containers[cmd[2]][1]
            return (0, out) if out is not None else (255, "Failed to initialize NVML: Unknown Error")
        if cmd[:2] == ["docker", "exec"] and cmd[3:5] == ["ollama", "ps"]:
            return ollama_rc, ollama_ps
        raise AssertionError(f"unexpected command {cmd}")
    return run


def test_healthy_cdi_containers_pass():
    r = gw.check(runner({"ollama": (CDI, GPU_LINE), "llama-heretic": (CDI, GPU_LINE),
                         "immich_server": ("[]", None)}, ollama_ps=OLLAMA_GPU))
    assert r.problems == [] and r.notes == [] and r.state == "ok"


def test_container_that_lost_the_gpu_is_a_problem():
    r = gw.check(runner({"ollama": (CDI, None)}))
    assert r.problems == ["ollama can't see the GPU (Failed to initialize NVML: Unknown Error)"]


def test_model_on_cpu_is_a_problem():
    r = gw.check(runner({"ollama": (CDI, GPU_LINE)}, ollama_ps=OLLAMA_CPU))
    assert r.problems == ["ollama runs qwen3.5:9b on 100% CPU (host RAM, not VRAM)"]


def test_model_split_across_cpu_and_gpu_is_a_problem():
    r = gw.check(runner({"ollama": (CDI, GPU_LINE)}, ollama_ps=OLLAMA_MIXED))
    assert r.problems == ["ollama runs qwen3.5:9b on 37%/63% CPU/GPU (host RAM, not VRAM)"]


def test_model_sized_in_mb_on_cpu_is_still_caught():
    ps = ollama_table(("qwen3:0.6b", "7df6b6e09427", "523 MB", "100% CPU", "4096", "4 minutes from now"))
    r = gw.check(runner({"ollama": (CDI, GPU_LINE)}, ollama_ps=ps))
    assert r.problems == ["ollama runs qwen3:0.6b on 100% CPU (host RAM, not VRAM)"]


def test_old_style_gpu_request_is_a_note_not_a_problem():
    r = gw.check(runner({"llama-heretic": (OLD, GPU_LINE)}))
    assert r.problems == []
    assert r.notes == ["llama-heretic uses driver: nvidia; a daemon-reload can drop its GPU (use CDI)"]


def test_containers_without_gpu_are_not_probed():
    r = gw.check(runner({"immich_server": ("[]", None)}))  # exec would fail if probed
    assert r.problems == [] and r.state == "ok"


def test_host_without_gpu_is_not_applicable():
    r = gw.check(runner({}, host_gpu=False))
    assert r.state == "na" and r.problems == []


def test_docker_down_is_unknown_not_ok():
    r = gw.check(runner({}, docker_up=False))
    assert r.state == "unknown"


def test_host_driver_failing_is_unknown_not_no_gpu():
    r = gw.check(runner({}, host_smi=(9, "Failed to initialize NVML: Unknown Error")))
    assert r.state == "unknown"


def test_ollama_ps_error_is_unknown_not_clean():
    r = gw.check(runner({"ollama": (CDI, GPU_LINE)}, ollama_ps="Error: server busy", ollama_rc=1))
    assert r.state == "unknown" and r.problems == []


def _sender(sent, ok=True):
    def send(text):
        sent.append(text)
        return ok
    return send


def test_alert_only_on_change_and_on_recovery(tmp_path):
    state = tmp_path / "gpu-watch.json"
    sent = []
    bad = gw.Result(state="problem", problems=["ollama can't see the GPU (x)"], restart=["ollama"])
    good = gw.Result(state="ok")
    gw.alert_on_change(bad, state, _sender(sent))
    gw.alert_on_change(bad, state, _sender(sent))       # same problem: no repeat
    gw.alert_on_change(good, state, _sender(sent))      # recovery: one message
    gw.alert_on_change(good, state, _sender(sent))
    assert len(sent) == 2
    assert "ollama can't see the GPU" in sent[0] and "docker restart ollama" in sent[0]
    assert "back on the GPU" in sent[1]


def test_failed_send_is_retried_next_run(tmp_path):
    state = tmp_path / "gpu-watch.json"
    sent = []
    bad = gw.Result(state="problem", problems=["ollama runs m on 100% CPU (host RAM, not VRAM)"])
    gw.alert_on_change(bad, state, _sender(sent, ok=False))   # Telegram down
    gw.alert_on_change(bad, state, _sender(sent, ok=True))    # next run: sent again
    gw.alert_on_change(bad, state, _sender(sent, ok=True))    # now recorded: quiet
    assert len(sent) == 2


def test_cpu_message_has_no_html_tags():
    # lib/notify.sh sends parse_mode HTML; a bare <word> makes Telegram reject the message.
    msg = gw._message(gw.Result(state="problem", problems=["ollama runs m on 100% CPU (x)"]))
    assert "<" not in msg and ">" not in msg


def test_cron_recovers_sigkilled_holder_shared_across_checkouts(tmp_path, monkeypatch, capsys):
    import os
    import select
    import signal
    import subprocess

    host_dir = tmp_path / "persistent" / "uncle-j" / "render-gpu"
    checkout_a = tmp_path / "checkout-a"
    checkout_b = tmp_path / "checkout-b"
    for checkout in (checkout_a, checkout_b):
        checkout.mkdir()
    env = {**os.environ, "PYTHONPATH": str(SCRIPT.parent)}
    env.pop("UNCLE_J_RENDER_GPU_STATE", None)
    holder = """
import sys
import render_gpu as gpu
gpu.running = lambda name: name == gpu.HERETIC
gpu.docker = lambda *args: None
with gpu.lease():
    gpu.mark(gpu.COMFY_PENDING)
    print(gpu.STATE, flush=True)
    sys.stdin.read()
"""
    peer = """
import render_gpu as gpu
assert gpu.busy()
gpu.running = lambda name: False
def unexpected_docker(*args):
    raise AssertionError(args)
gpu.docker = unexpected_docker
with gpu.lease():
    assert gpu.busy()
assert gpu.busy()
"""
    gpu = gw.render_gpu
    monkeypatch.setattr(gpu, "STATE", host_dir)
    calls = []
    monkeypatch.setattr(gpu, "running", lambda name: name == "comfyui")
    monkeypatch.setattr(gpu, "docker", lambda *args: calls.append(args))
    monkeypatch.setattr(gw, "check", lambda: gw.Result())
    monkeypatch.setattr(gw, "alert_on_change", lambda *args: False)
    monkeypatch.setattr(gw, "restart_heretic", lambda: None)
    monkeypatch.setenv("PATH", os.environ["PATH"])       # --cron extends PATH; undo it after

    with subprocess.Popen([sys.executable, "-c", holder], cwd=checkout_a, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env={**env, "XDG_STATE_HOME": str(host_dir.parents[1])}) as proc:
        try:
            assert select.select([proc.stdout], [], [], 5)[0]
            assert Path(proc.stdout.readline().strip()) == host_dir
            subprocess.run([sys.executable, "-c", peer], cwd=checkout_b, check=True, timeout=5,
                           env={**env, "XDG_STATE_HOME": str(tmp_path / "other"),
                                "UNCLE_J_RENDER_GPU_STATE": str(host_dir)})
            assert gw.main(["--cron"]) == 0
            assert calls == []
        finally:
            proc.kill()
            assert proc.wait(timeout=5) == -signal.SIGKILL

    assert gw.main(["--check"]) == 0
    assert calls == []
    assert gw.main(["--cron"]) == 0
    assert calls == [("stop", "comfyui"), ("start", "llama-heretic")]
    assert "restarted llama-heretic after an interrupted render" in capsys.readouterr().out
    assert gw.main(["--cron"]) == 0
    assert len(calls) == 2


class CrashedHeretic:
    """llama-heretic as `docker inspect` reports it, and the starts tried on it."""
    def __init__(self, boot):
        self.state, self.start_rc, self.starts, self.boot = "exited 255", 0, 0, boot

    def run(self, cmd, timeout=30):
        if cmd[:2] == ["docker", "inspect"]:
            assert cmd[-1] == "llama-heretic"
            return (0, self.state) if self.state else (1, "No such object")
        assert cmd == ["bash", str(gw.ROOT / "scripts" / "heretic.sh"), "up", "-d"]
        self.starts += 1
        if self.start_rc == 0:
            self.state = "running 0"
        return self.start_rc, "could not select device driver"


@pytest.fixture
def heretic(tmp_path, monkeypatch):
    boot = tmp_path / "boot_id"
    boot.write_text("boot-a\n")
    monkeypatch.setattr(gw, "BOOT_ID", boot)
    monkeypatch.setattr(gw, "HERETIC_TRIES", tmp_path / "state" / "heretic-boot.json")
    monkeypatch.setattr(gw.render_gpu, "game_session_open", lambda: False)
    monkeypatch.setattr(gw.render_gpu, "busy", lambda: False)
    return CrashedHeretic(boot)


@pytest.mark.parametrize("state", ["exited 255", "exited 128"])
def test_crashed_heretic_is_started_once(heretic, state, capsys):
    heretic.state = state
    assert gw.restart_heretic(heretic.run) is None
    assert gw.restart_heretic(heretic.run) is None       # running now
    assert heretic.starts == 1
    assert "started llama-heretic after a crash" in capsys.readouterr().out


@pytest.mark.parametrize("state", ["exited 0", "exited 137", "exited 143", "running 0", None])
def test_deliberate_stop_or_no_container_is_left_alone(heretic, state):
    heretic.state = state
    assert gw.restart_heretic(heretic.run) is None
    assert heretic.starts == 0


def test_three_failed_starts_a_boot_then_a_problem(heretic):
    heretic.start_rc = 1
    results = [gw.restart_heretic(heretic.run) for _ in range(5)]
    assert results[:2] == [None, None] and all(results[2:])
    assert heretic.starts == 3
    heretic.boot.write_text("boot-b\n")
    assert gw.restart_heretic(heretic.run) is None       # a new boot starts the count over
    assert heretic.starts == 4


@pytest.mark.parametrize("taken", ["game_session_open", "busy"])
def test_gpu_in_use_waits_without_using_a_try(heretic, monkeypatch, taken):
    monkeypatch.setattr(gw.render_gpu, taken, lambda: True)
    for _ in range(5):
        assert gw.restart_heretic(heretic.run) is None
    assert heretic.starts == 0 and not gw.HERETIC_TRIES.exists()


def test_damaged_counter_starts_over(heretic):
    gw.HERETIC_TRIES.parent.mkdir()
    gw.HERETIC_TRIES.write_text("[]")
    assert gw.restart_heretic(heretic.run) is None
    assert heretic.starts == 1


def test_cron_finds_freeplay_and_reports_heretic_down(tmp_path, monkeypatch):
    freeplay = tmp_path / ".local" / "bin" / "freeplay"
    freeplay.parent.mkdir(parents=True)
    freeplay.write_text("#!/bin/sh\nexit 0\n")
    freeplay.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")          # what cron gives us
    monkeypatch.delenv("FREEPLAY_IGNORE", raising=False)
    monkeypatch.setattr(gw.render_gpu, "recover", lambda: False)
    game_seen, sent = [], []

    def down():
        game_seen.append(gw.render_gpu.game_session_open())
        return "llama-heretic is down after a crash"
    monkeypatch.setattr(gw, "restart_heretic", down)
    monkeypatch.setattr(gw, "check", lambda: gw.Result())
    monkeypatch.setattr(gw, "STATE", tmp_path / "gpu-watch.json")
    monkeypatch.setattr(gw, "telegram", _sender(sent))
    assert gw.main(["--cron"]) == 1
    assert game_seen == [True]
    assert len(sent) == 1
    assert "just heretic up -d" in sent[0] and "off the GPU" not in sent[0]


def test_containers_of_a_dead_image_job_are_started_again(tmp_path, monkeypatch):
    import os
    import subprocess
    monkeypatch.setattr(gw, "PARKED", tmp_path / "comfy-parked.json")
    calls = []

    def run(cmd, timeout=30):
        calls.append(cmd)
        return 0, "restarted immich_server"
    assert gw.restore_parked(run) is None and calls == []      # no image job stopped anything
    gw.PARKED.write_text("{}")
    assert gw.restore_parked(run) == "restarted immich_server"
    assert calls[0][1].endswith("scripts/comfy_job.py") and calls[0][2] == "--restore-parked"
    assert gw.restore_parked(lambda *a, **k: (0, "nothing parked")) is None    # its job still runs
    assert "could not restart" in gw.restore_parked(lambda *a, **k: (1, "could not restart x"))

    # The real script, a dead job's marker and a fake docker: the name and the answer have to fit.
    root = tmp_path / "checkout"
    (root / "scripts").mkdir(parents=True)
    (root / "state").mkdir()
    for src in SCRIPT.parent.glob("*.py"):
        (root / "scripts" / src.name).symlink_to(src)
    for name in ("comfy_job.py", "gpu_watch.py"):      # these two look for the checkout from their own path
        (root / "scripts" / name).unlink()
        (root / "scripts" / name).write_text((SCRIPT.parent / name).read_text())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/docker.log\n')
    (bin_dir / "docker").chmod(0o755)
    dead = subprocess.Popen(["true"])
    dead.wait()
    marker = root / "state" / "comfy-parked.json"
    marker.write_text(json.dumps({"pid": dead.pid, "names": ["immich_server"], "at": "x"}))
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(gw, "PARKED", marker)
    monkeypatch.setattr(gw, "__file__", str(root / "scripts" / "gpu_watch.py"))
    assert "restarted immich_server" in gw.restore_parked()
    assert (tmp_path / "docker.log").read_text() == "start immich_server\n"
    assert not marker.exists()
