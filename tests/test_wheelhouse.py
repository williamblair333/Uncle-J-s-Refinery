"""wheelhouse.sh build must not replace good offline copies after a failed step. Fake uv, uvx and tar; scratch folders."""

import os
from pathlib import Path
import subprocess

import pytest

REPO = Path(__file__).resolve().parents[1]

FAKE_UV = """#!/usr/bin/env bash
[ "$1 $2" = "pip freeze" ] || exit 9
printf '%s' "$FAKE_FREEZE"
exit "${FAKE_FREEZE_RC:-0}"
"""
# pip wheel: one wheel per requirement, none for an empty file, exit 0 either way (as pip does).
FAKE_UVX = """#!/usr/bin/env bash
while [ $# -gt 0 ]; do case "$1" in -r) req=$2 ;; -w) out=$2 ;; esac; shift; done
while read -r line; do [ -n "$line" ] && : > "$out/${line%%=*}.whl"; done < "$req"
exit 0
"""
FAKE_TAR = """#!/usr/bin/env bash
[ -z "${FAKE_TAR_RC:-}" ] || exit "$FAKE_TAR_RC"
while [ $# -gt 0 ]; do case "$1" in -czf) : > "$2" ;; esac; shift; done
"""


def _build(tmp_path: Path, **answer: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    root = tmp_path / "root"
    python = tmp_path / "cpython-3.11-test" / "bin" / "python3"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n")
    python.chmod(0o755)
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "bin" / "python").symlink_to(python)
    house = tmp_path / "house"
    for name, text in ((".venv", "good"), (".venv.old", "older")):
        (house / name).mkdir(parents=True)
        (house / name / "built-at").write_text(text)
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    for name, text in (("uv", FAKE_UV), ("uvx", FAKE_UVX), ("tar", FAKE_TAR)):
        (fakes / name).write_text(text)
        (fakes / name).chmod(0o755)
    env = {
        "PATH": f"{fakes}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "REFINERY_ROOT": str(root),
        "WHEELHOUSE_DIR": str(house),
        "FAKE_FREEZE": "alpha==1\nbeta==2\n",
        **answer,
    }
    res = subprocess.run(["bash", str(REPO / "scripts/wheelhouse.sh"), "build", ".venv"], env=env,
                         capture_output=True, text=True, timeout=60)
    return res, house


@pytest.mark.parametrize("answer", [
    {"FAKE_FREEZE": "", "FAKE_FREEZE_RC": "2"},
    {"FAKE_FREEZE": "alpha==1\n", "FAKE_FREEZE_RC": "2"},
    {"FAKE_FREEZE": ""},
    {"FAKE_TAR_RC": "2"},
])
def test_a_failed_step_keeps_the_copies(tmp_path: Path, answer: dict[str, str]) -> None:
    res, house = _build(tmp_path, **answer)
    assert res.returncode == 1, res.stdout + res.stderr
    assert "FAIL .venv" in res.stdout
    assert (house / ".venv" / "built-at").read_text() == "good"
    assert (house / ".venv.old" / "built-at").read_text() == "older"


def test_a_good_build_replaces_the_copies_and_keeps_the_previous(tmp_path: Path) -> None:
    res, house = _build(tmp_path, FAKE_FREEZE="alpha==1\nturbovecdb==0.1\nbeta==2\n")
    assert res.returncode == 0, res.stdout + res.stderr
    assert sorted(w.name for w in (house / ".venv" / "wheels").iterdir()) == ["alpha.whl", "beta.whl"]
    assert (house / ".venv.old" / "built-at").read_text() == "good"
