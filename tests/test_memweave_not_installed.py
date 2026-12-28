"""sync_memory.sh on an account that has no memweave: quiet, unless a store is there.

The worker account (agent) has neither the venv nor the store, and the Stop hook calls this
script at every turn end. Before this, each call printed an ERROR and exited 1, so the session
showed "Stop hook failed: exited with code 1" all day for a feature it does not have.
"""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYNC = ROOT / "scripts/memweave/sync_memory.sh"


def run(tmp_path, store=None):
    repo = tmp_path / "repo"
    (repo / "state").mkdir(parents=True)
    (repo / ".venv-memweave").mkdir()            # present but with no interpreter in it
    home = tmp_path / "home"
    (home / ".claude/projects").mkdir(parents=True)
    if store is not None:
        store.mkdir(parents=True)
    return subprocess.run(["bash", str(SYNC), "", "15"], capture_output=True, text=True,
                          check=False, env={"PATH": "/usr/bin:/bin", "HOME": str(home),
                                            "QF_MEMWEAVE_SYNC_ROOT": str(repo),
                                            **({"MEMWEAVE_WORKSPACE": str(store)}
                                               if store is not None else {})})


def test_no_venv_and_no_store_is_not_a_failure(tmp_path):
    result = run(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "not installed for this account" in result.stdout
    assert result.stderr == ""


def test_a_store_without_a_venv_is_still_an_error(tmp_path):
    result = run(tmp_path, store=tmp_path / "memory")
    assert result.returncode == 1
    assert "memweave venv missing" in result.stderr
    assert "going stale" in result.stderr


def test_the_skip_line_names_both_paths_it_looked_for(tmp_path):
    result = run(tmp_path)
    assert str(tmp_path / "repo/.venv-memweave") in result.stdout
    assert "no store at" in result.stdout
