"""Regression tests for past incidents, round 10."""
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
COMPOSE = sorted((REPO / "docker").glob("*/compose*.yaml"))
# The fallback for a host with no CDI spec; scripts/ollama-up.sh says so when it uses it.
OLD_STYLE_FALLBACK = REPO / "docker" / "ollama" / "compose.gpu.yaml"


def _services(path):
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("services", {})


# CHANGELOG: "2026-11-29 (late night) — ai-toolkit dataset mount writable"
# Cause: ai-toolkit writes its size and latent caches inside the dataset folder, which was mounted read-only.
def test_lora_dataset_mount_is_writable():
    mounts = [v for v in _services(REPO / "docker" / "ai-toolkit" / "compose.yaml")["ai-toolkit"]["volumes"]
              if "/data/datasets" in str(v)]
    assert len(mounts) == 1, mounts
    mount = mounts[0]
    if isinstance(mount, dict):
        assert not mount.get("read_only")
    else:
        # Whatever follows the container path is the option list; the host side has a ":-" default in it.
        options = mount.rpartition("/data/datasets")[2].lstrip(":").split(",")
        assert "ro" not in options


# HANDOFF: "2026-11-25 — dma64 freeze: cause found, GPU containers on CDI"
# Cause: with `driver: nvidia` (or `runtime:`/`gpus:`), a systemctl daemon-reload silently takes the GPU away.
def test_gpu_services_ask_for_the_gpu_through_cdi():
    gpu_services = []
    for path in COMPOSE:
        if path == OLD_STYLE_FALLBACK:
            continue
        for name, service in _services(path).items():
            where = f"{path.relative_to(REPO)}: {name}"
            assert "runtime" not in service and "gpus" not in service, where
            reservations = service.get("deploy", {}).get("resources", {}).get("reservations", {})
            for device in reservations.get("devices", []):
                assert device.get("driver") == "cdi", where
                assert device.get("device_ids"), where
                gpu_services.append(name)
    assert {"ai-toolkit", "comfyui", "llama-heretic", "ollama"} <= set(gpu_services)


# CHANGELOG: "2026-10-22 — justfiles in 18 repos; mirror-wiped work restored; branches archived"
# HANDOFF: "2026-11-22 — stall guard, comfy park restore, sweep follow-ups" (PRs merged on GitHub)
# Cause: Gitea mirrors into GitHub, so work merged through a clone whose origin is GitHub gets overwritten.
@pytest.mark.parametrize("origin, flagged", [
    ("https://github.com/williamblair333/demo.git", True),
    ("git@github.com:williamblair333/demo.git", True),
    ("https://gitea.home.arpa/bill/demo.git", False),
    ("https://github.com/someone-else/demo.git", False),
])
def test_waiting_flags_a_repo_whose_origin_is_github(tmp_path, origin, flagged):
    repo = tmp_path / "proj" / "demo"
    repo.mkdir(parents=True)
    (repo / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    for args in (["init", "-q", "-b", "side"], ["remote", "add", "origin", origin]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    out = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "waiting_sweep.py"), "--root", str(tmp_path / "proj"),
         "--memory-root", str(tmp_path / "none")],
        capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert "## demo" in out.stdout   # listed either way, so a missing flag isn't a missing repo
    assert ("origin is GitHub; repoint to Gitea" in out.stdout) is flagged
