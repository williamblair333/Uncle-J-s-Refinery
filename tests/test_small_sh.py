"""scripts/small.sh adds a host-only compose.override.yaml when one exists.

Stub `dcup` and `docker` record their argv, so nothing touches Docker.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "small.sh"


def _run(tmp_path: Path, args: list[str], override: bool, dcup: bool = True) -> list[str]:
    compose = tmp_path / "small"
    compose.mkdir(exist_ok=True)
    (compose / "compose.yaml").write_text("services: {}\n")
    ov = compose / "compose.override.yaml"
    if override:
        ov.write_text("services: {}\n")
    elif ov.exists():
        ov.unlink()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "argv.log"
    names = ["docker"] + (["dcup"] if dcup else [])
    for name in names:
        stub = bin_dir / name
        stub.write_text(f'#!/bin/sh\necho "{name} $*" > "{log}"\n')
        stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "SMALL_COMPOSE_DIR": str(compose),
           "DCUP_FALLBACK": str(tmp_path / "no-such-dcup")}
    subprocess.run(["bash", str(SCRIPT), *args], env=env, check=True, timeout=30)
    return log.read_text().split()


def test_up_without_override_uses_base_only(tmp_path: Path) -> None:
    argv = _run(tmp_path, ["up", "-d"], override=False)
    base = str(tmp_path / "small" / "compose.yaml")
    assert argv == ["dcup", "-f", base, "up", "-d"]


def test_up_with_override_adds_it_after_base(tmp_path: Path) -> None:
    argv = _run(tmp_path, ["up", "-d"], override=True)
    base = str(tmp_path / "small" / "compose.yaml")
    ov = str(tmp_path / "small" / "compose.override.yaml")
    # dcup takes the files before `up`: `dcup up -f a -f b` fails live with
    # "unknown shorthand flag: 'f'" (tc-vmh-01, 2026-12-18).
    assert argv == ["dcup", "-f", base, "-f", ov, "up", "-d"]


def test_other_subcommands_get_override_too(tmp_path: Path) -> None:
    argv = _run(tmp_path, ["logs", "--tail", "5"], override=True, dcup=False)
    assert argv[:2] == ["docker", "compose"]
    assert str(tmp_path / "small" / "compose.override.yaml") in argv
    assert argv[-3:] == ["logs", "--tail", "5"]
