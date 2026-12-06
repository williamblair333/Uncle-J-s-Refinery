"""`just gpu mtw2` costs Klarheit slots for good, so it must refuse without an explicit yes and
never do it silently. The script runs from a copied tree with every outside command stubbed, so
these tests can't touch the real timers, Ollama or state/."""
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FLAG = "--accept-klarheit-loss"
COMMANDS = ["systemctl", "docker", "curl", "nvidia-smi", "readlink"]


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "lib").mkdir()
    (tmp_path / "bin").mkdir()
    (tmp_path / "state").mkdir()
    shutil.copy(REPO / "scripts" / "gpu-mode.sh", tmp_path / "scripts" / "gpu-mode.sh")
    shutil.copy(REPO / "scripts" / "render_gpu.py", tmp_path / "scripts")
    calls = tmp_path / "calls.log"
    for name in COMMANDS:
        _script(tmp_path / "bin" / name, f'echo "{name} $*" >> "{calls}"\n')
    _script(tmp_path / "scripts" / "heretic.sh", f'echo "heretic $*" >> "{calls}"\n')
    (tmp_path / "lib" / "notify.sh").write_text(f'notify_send_text() {{ echo "ALERT $1" >> "{calls}"; }}\n')
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=1:x\nTELEGRAM_CHAT_ID=2\n")
    return tmp_path


def _script(path, body):
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _run(tree, *args):
    env = {**os.environ, "PATH": f"{tree / 'bin'}:{os.environ['PATH']}"}
    env["UNCLE_J_RENDER_GPU_STATE"] = str(tree / "lease")
    return subprocess.run(
        ["bash", str(tree / "scripts" / "gpu-mode.sh"), *args], env=env, capture_output=True, text=True, timeout=30
    )


def _calls(tree):
    log = tree / "calls.log"
    return log.read_text() if log.exists() else ""


def test_mtw2_without_flag_refuses_and_touches_nothing(tree):
    result = _run(tree, "mtw2")
    assert result.returncode == 3
    assert FLAG in result.stderr
    assert _calls(tree) == ""
    assert not (tree / "state" / "gpu-mode").exists()


def test_mtw2_with_flag_stops_timers_and_alerts(tree):
    result = _run(tree, "mtw2", FLAG)
    assert result.returncode == 0, result.stderr
    calls = _calls(tree)
    assert "systemctl --user disable --now" in calls
    assert "docker stop ollama" in calls
    assert "ALERT GPU mode mtw2" in calls
    assert (tree / "state" / "gpu-mode").read_text().strip() == "mtw2"


def test_mtw2_again_needs_no_flag_and_sends_no_second_alert(tree):
    (tree / "state" / "gpu-mode").write_text("mtw2\n")
    result = _run(tree, "mtw2")
    assert result.returncode == 0, result.stderr
    assert "ALERT" not in _calls(tree)


def test_failed_alert_does_not_stop_the_switch(tree):
    (tree / "lib" / "notify.sh").write_text("notify_send_text() { return 1; }\n")
    result = _run(tree, "mtw2", FLAG)
    assert result.returncode == 0, result.stderr
    assert "Telegram alert not sent" in result.stderr
    assert (tree / "state" / "gpu-mode").read_text().strip() == "mtw2"


def test_missing_telegram_credentials_warn_instead_of_silently_skipping(tree):
    (tree / ".env").write_text("")
    env = {k: v for k, v in os.environ.items() if not k.startswith("TELEGRAM_")}
    env["UNCLE_J_RENDER_GPU_STATE"] = str(tree / "lease")
    env["PATH"] = f"{tree / 'bin'}:{env['PATH']}"
    result = subprocess.run(
        ["bash", str(tree / "scripts" / "gpu-mode.sh"), "mtw2", FLAG], env=env, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert "Telegram alert not sent" in result.stderr
    assert "ALERT" not in _calls(tree)


def test_shared_after_mtw2_reports_time_off(tree):
    (tree / "state" / "gpu-mode").write_text("mtw2\n")
    result = _run(tree, "shared")
    assert result.returncode == 0, result.stderr
    calls = _calls(tree)
    assert "ALERT GPU mode shared" in calls and "min off" in calls
    assert "docker start ollama" in calls
    assert not (tree / "state" / "gpu-mode").exists()


def test_failed_heretic_still_brings_klarheit_back_and_exits_nonzero(tree):
    (tree / "state" / "gpu-mode").write_text("mtw2\n")
    _script(tree / "scripts" / "heretic.sh", "exit 1\n")
    result = _run(tree, "shared")
    assert result.returncode == 1
    calls = _calls(tree)
    assert "docker start ollama" in calls
    assert "systemctl --user enable --now" in calls
    assert "Heretic didn't come up" in result.stderr


def test_failure_after_timers_stop_still_records_mtw2(tree):
    _script(tree / "scripts" / "heretic.sh", "exit 1\n")
    result = _run(tree, "mtw2", FLAG)
    assert result.returncode != 0
    assert (tree / "state" / "gpu-mode").read_text().strip() == "mtw2"


@pytest.mark.parametrize(
    ("stop_rc", "error"),
    [
        (1, "ollama is still running; not starting Heretic"),
        (0, "ollama is still running after stop; not starting Heretic"),
    ],
    ids=["stop-fails", "still-running-after-stop"],
)
def test_mtw2_does_not_start_heretic_while_ollama_is_running(tree, stop_rc, error):
    _script(
        tree / "bin" / "docker",
        f"""echo "docker $*" >> "{tree / 'calls.log'}"
case "$1" in
    inspect)
        if [[ "$2" == -f ]]; then echo true; fi
        exit 0
        ;;
    stop) exit {stop_rc} ;;
esac
""",
    )
    result = _run(tree, "mtw2", FLAG)
    assert result.returncode != 0
    assert error in result.stderr
    calls = _calls(tree)
    assert "docker stop ollama" in calls
    assert "heretic up" not in calls
    assert (tree / "state" / "gpu-mode").read_text().strip() == "mtw2"


NO_OLLAMA = """echo "docker $*" >> "{calls}"
case "$1" in
    inspect|start)
        echo "Error response from daemon: No such container: ollama" >&2
        exit 1
        ;;
esac
"""


def test_mtw2_without_ollama_container_still_starts_heretic(tree):
    _script(tree / "bin" / "docker", NO_OLLAMA.format(calls=tree / "calls.log"))
    result = _run(tree, "mtw2", FLAG)
    assert result.returncode == 0, result.stderr
    calls = _calls(tree)
    assert "no ollama container" in result.stderr
    assert "docker inspect ollama" in calls
    assert "docker stop ollama" not in calls
    assert "heretic up -d --force-recreate" in calls
    assert (tree / "state" / "gpu-mode").read_text().strip() == "mtw2"


def test_shared_without_ollama_container_still_brings_timers_back(tree):
    (tree / "state" / "gpu-mode").write_text("mtw2\n")
    _script(tree / "bin" / "docker", NO_OLLAMA.format(calls=tree / "calls.log"))
    result = _run(tree, "shared")
    assert result.returncode == 0, result.stderr
    assert "systemctl --user enable --now" in _calls(tree)
    assert "ollama" in result.stderr  # says the container wasn't there


def test_timer_with_no_unit_file_does_not_abort_the_switch(tree):
    _script(tree / "bin" / "readlink", "exit 1\n")
    result = _run(tree, "mtw2", FLAG)
    assert result.returncode == 0, result.stderr
    assert "systemctl --user disable --now" in _calls(tree)


def test_shared_when_already_shared_sends_no_alert(tree):
    result = _run(tree, "shared")
    assert result.returncode == 0, result.stderr
    assert "ALERT" not in _calls(tree)


@pytest.mark.parametrize("mode", ["mtw2", "shared"])
def test_switch_refuses_before_touching_mode_or_timers(tree, mode):
    import fcntl

    lease = tree / "lease"
    lease.mkdir()
    with (lease / "render-gpu.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        result = _run(tree, mode, FLAG)
    assert result.returncode == 1
    assert "Retry after the render" in result.stderr
    assert not (tree / "state" / "gpu-mode").exists()
    assert _calls(tree) == ""
