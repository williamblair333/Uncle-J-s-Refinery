import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/lock_drift.py"


def executable(path, contents):
    path.write_text("#!/bin/sh\n" + contents, encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def check(tmp_path):
    venv = tmp_path / "fake-venv"
    (venv / "bin").mkdir(parents=True)
    executable(venv / "bin/python", """[ "$1" = "-I" ] && [ "$2" = "-c" ] || exit 98
printf '%s\\n' "$FAKE_METADATA"
""")
    uv = tmp_path / "uv"
    executable(uv, """[ "$1 $2 $3" = "sync --locked --dry-run" ] || exit 98
[ "$PWD" = "$FAKE_ROOT" ] || exit 98
[ "$UV_PROJECT_ENVIRONMENT" = "$FAKE_VENV" ] || exit 98
printf '%s\\n' "$FAKE_SYNC" >&2
""")
    extras_file = extras = tmp_path / "extras.txt"
    extras.write_text("# tracing hook\nLangFuse  # installed separately\nturbovec\n", encoding="utf-8")

    def run(*args, sync="", metadata=None, uv_missing=False, venv_missing=False, extras=None):
        if extras is not None:
            extras_file.write_text(extras, encoding="utf-8")
        return subprocess.run(
            [
                sys.executable, str(SCRIPT),
                "--venv", str(tmp_path / "missing" if venv_missing else venv),
                "--extras", str(extras_file), *args,
            ],
            cwd=tmp_path,
            env={
                **os.environ,
                "PATH": str(tmp_path / "missing" if uv_missing else tmp_path),
                "FAKE_ROOT": str(ROOT),
                "FAKE_VENV": str(venv),
                "FAKE_SYNC": sync,
                "FAKE_METADATA": json.dumps(metadata or {}),
            },
            capture_output=True,
            text=True,
        )

    return run


def test_clean(check):
    result = check(sync="Would make no changes")
    assert result.returncode == 0
    assert "matches uv.lock" in result.stdout


def test_allowlisted_extra_and_dependency_closure(check):
    result = check(
        sync=" - langfuse==1\n - HTTPX_2==2\n - nested.dep==3",
        metadata={
            "langfuse": ['httpx-2>=2; python_version < "3.0"'],
            "httpx-2": ["nested_dep", "LangFuse"],
        },
    )
    assert result.returncode == 0


def test_unlisted_package(check):
    result = check(
        sync=" - opt-dep==1",
        metadata={"Langfuse": ['opt_dep; extra == "optional"']},
    )
    assert result.returncode == 1
    assert "unexpected packages: opt-dep==1" in result.stdout


def test_missing_lock_package(check):
    result = check(sync=" + locked-package==2")
    assert result.returncode == 1
    assert "not as locked: locked-package==2" in result.stdout


def test_a_stalled_uv_times_out_as_unavailable_not_a_hang(tmp_path):
    venv = tmp_path / "v"
    (venv / "bin").mkdir(parents=True)
    executable(venv / "bin/python", "printf '{}\\n'\n")
    executable(tmp_path / "uv", "sleep 30\n")
    extras = tmp_path / "extras.txt"
    extras.write_text("langfuse\n")
    started = time.monotonic()
    result = subprocess.run([sys.executable, str(SCRIPT), "--venv", str(venv), "--extras", str(extras)],
                            env={**os.environ, "PATH": f"{tmp_path}:/usr/bin:/bin", "LOCK_DRIFT_TIMEOUT": "1"},
                            capture_output=True, text=True, timeout=20)
    assert time.monotonic() - started < 15
    assert result.returncode == 2  # health turns 2 into a warning, never a failure
    assert "lock-drift: uv timed out after 1 s" in result.stdout


def test_version_change_reported_once_and_allowlisted_rebuild_skipped(check):
    result = check(sync=" - locked-package==3\n + locked-package==2\n - pysqlite3==0.6.0\n + pysqlite3==0.6.0",
                   extras="pysqlite3\n")
    assert result.returncode == 1
    assert "not as locked: locked-package==3 (lock has 2)" in result.stdout
    assert "unexpected" not in result.stdout and "pysqlite3" not in result.stdout


def test_uv_missing(check):
    result = check(uv_missing=True)
    assert result.returncode == 2
    assert "uv not found" in result.stdout


def test_venv_missing(check):
    result = check(venv_missing=True)
    assert result.returncode == 2
    assert "venv Python not found" in result.stdout


def test_json_shape(check):
    result = check("--json", sync=" - turbovec==1\n - surprise==2\n + locked==3")
    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "unexpected": ["surprise==2"],
        "missing": ["locked==3"],
    }
