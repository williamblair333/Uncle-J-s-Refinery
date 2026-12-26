import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tomllib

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
if [ -n "$4" ]; then printf '%s\\n' "$FAKE_IMPORTERS"; else printf '%s\\n' "$FAKE_METADATA"; fi
""")
    uv = tmp_path / "uv"
    executable(uv, """printf '%s\\n' "$*" >> "$FAKE_UV_LOG"
[ "$1 $2 $3" = "sync --locked --dry-run" ] || exit 98
[ "$PWD" = "$FAKE_ROOT" ] || exit 98
[ "$UV_PROJECT_ENVIRONMENT" = "$FAKE_VENV" ] || exit 98
printf '%s\\n' "$FAKE_SYNC" >&2
""")
    extras_file = extras = tmp_path / "extras.txt"
    extras.write_text("# tracing hook\nLangFuse  # installed separately\nturbovec\n", encoding="utf-8")

    def run(*args, sync="", metadata=None, uv_missing=False, venv_missing=False, extras=None, importers=None):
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
                "FAKE_IMPORTERS": json.dumps(importers or {}),
                "FAKE_UV_LOG": str(tmp_path / "uv.log"),
            },
            capture_output=True,
            text=True,
        )

    return run


def test_clean(check):
    result = check(sync="Would make no changes")
    assert result.returncode == 0
    assert "matches uv.lock" in result.stdout


@pytest.mark.parametrize("metadata, grouped", [({"Langfuse": []}, True), ({"httpx": []}, False)])
def test_the_tracing_group_is_compared_only_where_its_sdk_is_installed(check, tmp_path, metadata, grouped):
    assert check(metadata=metadata).returncode == 0
    assert ("--group tracing" in (tmp_path / "uv.log").read_text(encoding="utf-8")) is grouped


def test_the_tracing_sdk_is_locked_and_not_an_extra():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert [r for r in project["dependency-groups"]["tracing"] if r.startswith("langfuse")]
    assert "tracing" not in project["tool"]["uv"].get("default-groups", ["dev"])
    locked = {p["name"] for p in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]}
    assert "langfuse" in locked
    extras = (ROOT / "config/venv-extras.txt").read_text(encoding="utf-8").splitlines()
    assert "langfuse" not in [line.split("#")[0].strip().lower() for line in extras]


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


def test_a_newer_git_package_is_a_change_not_a_stray_to_remove(check):
    """2026-12-25: the main code server was listed as unexpected, with the command to uninstall it."""
    locked = next(p["version"] for p in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
                  if p["name"] == "jcodemunch-mcp")
    url = "git+https://github.com/jgravelle/jcodemunch-mcp.git@"
    result = check(sync=f" - jcodemunch-mcp==1.0.0 (from {url}{'a' * 40})\n + jcodemunch-mcp @ {url}{'b' * 40}")
    assert result.returncode == 1
    assert f"not as locked: jcodemunch-mcp==1.0.0 (lock has {locked} at bbbbbbbb)" in result.stdout
    assert "unexpected" not in result.stdout and "uninstall" not in result.stdout


def test_a_git_package_missing_from_the_venv_is_named(check):
    result = check(sync=" + not-in-lock @ git+https://example.org/x.git@" + "c" * 40)
    assert result.returncode == 1
    assert "not as locked: not-in-lock==git+https://example.org/x.git@" in result.stdout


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
    out = json.loads(result.stdout)
    assert out["unexpected"] == ["surprise==2"] and out["missing"] == ["locked==3"]
    assert [d["package"] for d in out["unexpected_detail"]] == ["surprise"]


def test_an_orphan_says_nothing_needs_it_and_hints_remove_and_undo_without_running_them(check, tmp_path):
    result = check(sync=" - filelock==4.0.12",
                   metadata={"jcodemunch-mcp": ['filelock>=4.3.0; extra == "semantic"'], "filelock": []},
                   importers={"filelock": []})
    assert result.returncode == 1
    assert "filelock==4.0.12: required by: none (optional extra of jcodemunch-mcp); imported by: none" in result.stdout
    assert "uv pip uninstall --python" in result.stdout and " filelock\n" in result.stdout
    assert "undo: uv pip install --python" in result.stdout and "filelock==4.0.12" in result.stdout
    calls = (tmp_path / "uv.log").read_text().splitlines()
    assert calls and all(c.startswith("sync --locked --dry-run") for c in calls)  # never uninstalls


def test_a_package_still_in_use_names_its_dependents_and_importers(check):
    result = check("--json", sync=" - six==1.0",
                   metadata={"old-lib": ["six>=1"], "Six": []}, importers={"six": ["repo:scripts/x.py"]})
    detail = json.loads(result.stdout)["unexpected_detail"][0]
    assert detail["required_by"] == ["old-lib"] and detail["optional_for"] == []
    assert detail["imported_by"] == ["repo:scripts/x.py"]
    assert detail["undo"].endswith("six==1.0")


def test_the_import_scan_finds_static_and_dynamic_imports(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import lock_drift
    finally:
        sys.path.pop(0)
    (tmp_path / "a.py").write_text("import pytest\n")
    (tmp_path / "b.py").write_text("x = __import__('pytest')\n")
    (tmp_path / "c.py").write_text("print('pytest is not imported here')\n")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "d.py").write_text("import pytest\n")
    out = subprocess.run([sys.executable, "-I", "-c", lock_drift.READ_IMPORTERS, json.dumps(["pytest", "no-such-dist"]),
                          str(tmp_path)], capture_output=True, text=True, timeout=120)
    hits = json.loads(out.stdout)
    assert {"repo:a.py", "repo:b.py"} <= set(hits["pytest"])
    assert "repo:c.py" not in hits["pytest"] and not any(".hidden" in h for h in hits["pytest"])
    assert hits["no-such-dist"] == []
