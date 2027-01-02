"""wheelhouse.sh build must not replace good offline copies after a failed step. Fake uv, uvx and tar; scratch folders."""

import os
from pathlib import Path
import shlex
import subprocess
import time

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


def _build(tmp_path: Path, proven: tuple[str, ...] = (), **answer: str) -> tuple[subprocess.CompletedProcess[str], Path]:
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
    for name in proven:
        (house / name / "verified-at").write_text("then")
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


def test_a_venv_on_the_systems_python_is_refused_not_archived(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "bin" / "python").symlink_to("/usr/bin/env")   # any program in /usr/bin
    res = subprocess.run(["bash", str(REPO / "scripts/wheelhouse.sh"), "build", ".venv"], capture_output=True, text=True,
                         timeout=60, env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "REFINERY_ROOT": str(root),
                                          "WHEELHOUSE_DIR": str(tmp_path / "house")})
    assert res.returncode == 1 and "the system's Python in /usr" in res.stdout, res.stdout + res.stderr


@pytest.mark.parametrize(("freeze", "proven"), [("alpha==1\n", True), ("other==1\n", False)])
def test_only_a_rebuild_with_every_package_proves_a_copy(tmp_path: Path, freeze: str, proven: bool) -> None:
    copy, fakes = tmp_path / "house" / ".venv", tmp_path / "fakes"
    python = tmp_path / "tmp" / "unused"
    fakes.mkdir()
    (copy / "wheels").mkdir(parents=True)
    (copy / "wheels" / "alpha.whl").write_text("")
    (copy / "verified-at").write_text("an older proof")
    for name, text in (("built-at", "now"), ("python-name", "cpython-3.11-test"), ("requirements.txt", "alpha==1\n")):
        (copy / name).write_text(text)
    python.parent.mkdir()
    for name, text in (("uv", '#!/bin/sh\n[ "$1 $2" != "pip freeze" ] || printf "%s" "$FAKE_FREEZE"\n'), ("tar", "#!/bin/sh\n")):
        (fakes / name).write_text(text)
        (fakes / name).chmod(0o755)
    res = subprocess.run(["bash", str(REPO / "scripts/wheelhouse.sh"), "verify", ".venv"], capture_output=True, text=True,
                         timeout=60, env={"PATH": f"{fakes}:{os.environ['PATH']}", "HOME": str(tmp_path),
                                          "REFINERY_ROOT": str(tmp_path), "WHEELHOUSE_DIR": str(tmp_path / "house"),
                                          "TMPDIR": str(python.parent), "FAKE_FREEZE": freeze})
    assert (res.returncode == 0) is proven, res.stdout + res.stderr
    assert (copy / "verified-at").exists() is proven
    assert not proven or "older" not in (copy / "verified-at").read_text()


def test_a_damaged_interpreter_archive_proves_nothing(tmp_path: Path) -> None:
    copy, fakes, scratch = tmp_path / "house" / ".venv", tmp_path / "fakes", tmp_path / "tmp"
    for folder in (copy / "wheels", fakes, scratch):
        folder.mkdir(parents=True)
    (copy / "wheels" / "alpha.whl").write_text("")
    for name, text in (("built-at", "now"), ("python-name", "cpython-3.11-test"), ("requirements.txt", "alpha==1\n")):
        (copy / name).write_text(text)
    # tar leaves a python3 behind and then fails, as it does on an archive that is cut off.
    tar = '#!/bin/sh\nmkdir -p "$2/cpython-3.11-test/bin"; : > "$2/cpython-3.11-test/bin/python3"; exit 2\n'
    for name, text in (("uv", '#!/bin/sh\n[ "$1 $2" != "pip freeze" ] || echo alpha==1\n'), ("tar", tar)):
        (fakes / name).write_text(text)
        (fakes / name).chmod(0o755)
    env = {"PATH": f"{fakes}:{os.environ['PATH']}", "HOME": str(tmp_path), "REFINERY_ROOT": str(tmp_path),
           "WHEELHOUSE_DIR": str(tmp_path / "house"), "TMPDIR": str(scratch), "WHEELHOUSE_PYTHON_DIR": str(tmp_path / "pythons")}
    script = str(REPO / "scripts/wheelhouse.sh")
    res = subprocess.run(["bash", script, "verify", ".venv"], capture_output=True, text=True, timeout=60, env=env)
    assert res.returncode == 1 and not (copy / "verified-at").exists(), res.stdout + res.stderr
    res = subprocess.run(["bash", script, "restore", ".venv", str(tmp_path / "new")], capture_output=True, text=True, timeout=60, env=env)
    assert res.returncode != 0 and not (tmp_path / "pythons/cpython-3.11-test").exists(), res.stdout + res.stderr


def test_the_weekly_job_verifies_also_when_one_build_failed(tmp_path: Path) -> None:
    (tmp_path / "house").mkdir()
    res = subprocess.run(["bash", str(REPO / "scripts/wheelhouse.sh"), "cron"], capture_output=True, text=True, timeout=60,
                         env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "REFINERY_ROOT": str(tmp_path),
                              "WHEELHOUSE_DIR": str(tmp_path / "house")})
    assert res.returncode == 1
    assert "FAIL .venv: no venv" in res.stdout and "FAIL verify .venv:" in res.stdout, res.stdout + res.stderr


@pytest.mark.parametrize(("files", "said"), [
    ({}, "warn no offline copy"),
    ({"built-at": 0}, "warn offline copy of .venv is built but not proven"),
    ({"built-at": 0, "verified-at": 12}, "warn offline copy of .venv was last proven 12d ago"),
    ({"built-at": 1, "verified-at": 1}, "ok offline copy of .venv rebuilt it offline 1d ago"),
])
def test_the_health_check_counts_only_proven_copies(tmp_path: Path, files: dict[str, int], said: str) -> None:
    text = (REPO / "healthcheck.sh").read_text()
    body = text[text.index("check_wheelhouse() {"):]
    copy = tmp_path / "state" / "wheelhouse" / ".venv"
    copy.mkdir(parents=True)
    for name, days in files.items():
        (copy / name).write_text("")
        then = time.time() - days * 86400 - 60
        os.utime(copy / name, (then, then))
    script = ("step() { :; }; hint() { :; }; feature_disabled() { return 1; }\n"
              'warn() { echo "warn $*"; }; ok() { echo "ok $*"; }\n'
              f"REPO_ROOT={shlex.quote(str(tmp_path))}\n{body[:body.index(chr(10) + '}' + chr(10)) + 3]}check_wheelhouse\n")
    res = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    assert said in res.stdout.splitlines()[0], res.stdout + res.stderr


def test_a_good_build_replaces_the_copies_and_keeps_the_previous(tmp_path: Path) -> None:
    res, house = _build(tmp_path, FAKE_FREEZE="alpha==1\nturbovecdb==0.1\nbeta==2\n")
    assert res.returncode == 0, res.stdout + res.stderr
    assert sorted(w.name for w in (house / ".venv" / "wheels").iterdir()) == ["alpha.whl", "beta.whl"]
    assert (house / ".venv.old" / "built-at").read_text() == "good"


@pytest.mark.parametrize(("proven", "kept"), [
    ((".venv.old",), "older"),          # the newer copy never rebuilt the venv
    ((".venv", ".venv.old"), "good"),
    ((".venv",), "good"),
    ((), "good"),
])
def test_the_last_proven_copy_is_not_given_up_for_an_unproven_one(tmp_path: Path, proven: tuple[str, ...], kept: str) -> None:
    res, house = _build(tmp_path, proven=proven)
    assert res.returncode == 0, res.stdout + res.stderr
    assert (house / ".venv.old" / "built-at").read_text() == kept
    assert (house / ".venv" / "built-at").read_text() not in ("good", "older")
    assert not (house / ".venv" / "verified-at").exists()
