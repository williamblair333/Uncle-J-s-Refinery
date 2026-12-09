"""scripts/heretic.sh: `up` goes through dcup when installed; everything else is docker compose.

Stub dcup/docker on PATH record their argv, so no container is touched.
"""
import os
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
SCRIPT = _REPO / "scripts" / "heretic.sh"
COMPOSE = _REPO / "docker" / "llama-heretic" / "compose.yaml"


def _run(tmp_path, args, dcup=True, *, freeplay_status=None, freeplay_ignore=False):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    for name in ["docker"] + (["dcup"] if dcup else []):
        stub = bin_dir / name
        stub.write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> {log}\n')
        stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin",
           "UNCLE_J_RENDER_GPU_STATE": str(tmp_path / "lease"),
           "DCUP_FALLBACK": str(tmp_path / "no-dcup")}
    if freeplay_status is not None:
        stub = bin_dir / "freeplay"
        stub.write_text(
            '#!/usr/bin/env bash\n'
            f'echo "freeplay $*" >> "{tmp_path / "freeplay.log"}"\n'
            '[[ "$#" == 1 && "$1" == active ]] || exit 2\n'
            f'exit {freeplay_status}\n'
        )
        stub.chmod(0o755)
        env.pop("FREEPLAY_IGNORE", None)
    if freeplay_ignore:
        env["FREEPLAY_IGNORE"] = "1"
    subprocess.run(["bash", str(SCRIPT), *args], env=env, check=True)
    return log.read_text().splitlines()


def test_up_goes_through_dcup(tmp_path):
    assert _run(tmp_path, ["up", "-d"]) == [f"dcup up -f {COMPOSE} -d"]


def test_other_subcommands_use_docker_compose(tmp_path):
    assert _run(tmp_path, ["logs", "--tail", "5"]) == [f"docker compose -f {COMPOSE} logs --tail 5"]
    assert _run(tmp_path, ["down"])[-1] == f"docker compose -f {COMPOSE} down"


def test_up_without_dcup_falls_back_to_compose(tmp_path):
    assert _run(tmp_path, ["up", "-d"], dcup=False) == [f"docker compose -f {COMPOSE} up -d"]


def test_up_refuses_during_render(tmp_path):
    import fcntl

    import pytest

    lease = tmp_path / "lease"
    lease.mkdir()
    with (lease / "render-gpu.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        with pytest.raises(subprocess.CalledProcessError) as error:
            _run(tmp_path, ["up", "-d"])
    assert error.value.returncode == 1
    assert not (tmp_path / "calls.log").exists()


@pytest.mark.parametrize("args", [["up", "-d"], ["start"], ["restart"]])
def test_start_commands_refuse_during_freeplay(tmp_path, capfd, args):
    with pytest.raises(subprocess.CalledProcessError) as error:
        _run(tmp_path, args, freeplay_status=0)
    assert error.value.returncode == 1
    assert not (tmp_path / "calls.log").exists()
    assert (tmp_path / "freeplay.log").read_text().splitlines() == ["freeplay active"]
    assert "freeplay restore" in capfd.readouterr().err


def test_up_goes_through_dcup_when_freeplay_inactive(tmp_path):
    assert _run(tmp_path, ["up", "-d"], freeplay_status=1) == [f"dcup up -f {COMPOSE} -d"]
    assert (tmp_path / "freeplay.log").read_text().splitlines() == ["freeplay active"]


def test_up_goes_through_dcup_when_freeplay_ignored(tmp_path):
    assert _run(tmp_path, ["up", "-d"], freeplay_status=0, freeplay_ignore=True) == [
        f"dcup up -f {COMPOSE} -d"
    ]


def test_logs_proceed_during_freeplay(tmp_path):
    assert _run(tmp_path, ["logs"], freeplay_status=0) == [f"docker compose -f {COMPOSE} logs"]


def test_down_stops_and_keeps_the_container_during_freeplay(tmp_path, capfd):
    # freeplay restore can only `docker start` the container it journaled; `down` would remove it
    # (2026-12-09: restore failed "No such container: llama-heretic").
    assert _run(tmp_path, ["down", "-t", "5"], freeplay_status=0) == [
        f"docker compose -f {COMPOSE} stop -t 5"
    ]
    assert "freeplay restore" in capfd.readouterr().err


def test_down_removes_when_freeplay_inactive_or_ignored(tmp_path):
    assert _run(tmp_path, ["down"], freeplay_status=1)[-1] == f"docker compose -f {COMPOSE} down"
    assert _run(tmp_path, ["down"], freeplay_status=0, freeplay_ignore=True)[-1] == (
        f"docker compose -f {COMPOSE} down"
    )
