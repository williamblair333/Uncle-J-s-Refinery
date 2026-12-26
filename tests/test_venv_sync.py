"""scripts/venv_sync.py against a fake uv, fake servers and a fake systemctl."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/venv_sync.py"
OLD = "git+https://example.test/jcodemunch-mcp.git@aaa111"
NEW = "git+https://example.test/jcodemunch-mcp.git@bbb222"

# The installed version is a word in the file `installed`; the lock wants "new".
UV = f"""#!/bin/bash
echo "uv $*" >> calls
case "$*" in
  *--check*)
    [ -e check-broken ] && {{ echo "error: no lockfile"; exit 2; }}
    [ "$(cat installed)" = new ] && exit 0
    echo "Would install 1 package"
    echo " - jcodemunch-mcp==1.0 (from {OLD})"
    echo " + jcodemunch-mcp @ {NEW}"
    echo "The environment is outdated"; exit 1 ;;
  sync*) [ -e sync-broken ] && {{ echo "no network"; exit 1; }}; echo new > installed ;;
  pip*) echo old > installed ;;
esac
"""
SERVER = """#!/bin/bash
[ -e new-is-broken ] && [ "$(cat installed)" = new ] && { echo "ImportError: boom"; exit 1; }
echo 1.0
"""
PYTHON = """#!/bin/bash
echo "rebuild $3" >> calls
[ -e rebuild-broken ] && exit 1
echo '{"success": true}'
"""
SYSTEMCTL = """#!/bin/bash
echo "systemctl $*" >> calls
[[ "$*" == *" start "* && -e watchers-broken ]] && exit 1
exit 0
"""
BENCH = """import sys, pathlib
open("calls", "a").write("bench " + sys.argv[1] + "\\n")
if sys.argv[1] == "compare":
    print("code fell"); sys.exit(3 if pathlib.Path("recall-worse").exists() else 0)
if pathlib.Path("bench-broken").exists():
    sys.exit(2)
print("history: recorded 2026-12-25")
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    files = {".venv/bin/uv": UV, ".venv/bin/python": PYTHON, "fake/systemctl": SYSTEMCTL,
             "scripts/recall_bench.py": BENCH, "installed": "old\n", "uv.lock": "locked\n",
             "pyproject.toml": "\n", "state/.keep": "",
             "lib/notify.sh": 'notify_send_text() { echo "$1" >> sent; }\n',
             **{f".venv/bin/{s}-mcp": SERVER for s in ("jcodemunch", "jdatamunch", "jdocmunch")}}
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)
    for cmd in (["init", "-q", "-b", "main"], ["add", "-f", "uv.lock", "pyproject.toml"],
                ["-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", "x"]):
        subprocess.run(["git", *cmd], cwd=root, check=True)
    return root


def sync(root: Path) -> tuple[int, str]:
    tmp = root.parent / "tmp"
    tmp.mkdir(exist_ok=True)
    env = {**os.environ, "QF_VENV_SYNC_ROOT": str(root), "TMPDIR": str(tmp),
           "PATH": f"{root / 'fake'}:{os.environ['PATH']}"}
    done = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)
    assert not (tmp / "uncle-j-uv-upgrade.lock.d").exists() or (root / "locked-by-other").exists()
    return done.returncode, done.stdout + done.stderr


def read(root: Path, name: str) -> str:
    path = root / name
    return path.read_text() if path.exists() else ""


def test_nothing_to_do_touches_nothing(repo: Path) -> None:
    (repo / "installed").write_text("new\n")
    assert sync(repo)[0] == 0
    assert read(repo, "calls") == "uv sync --inexact --frozen --check\n"


def test_the_tracing_sdk_is_synced_where_it_is_installed(repo: Path) -> None:
    (repo / ".venv/lib/python3.11/site-packages/langfuse-3.15.0.dist-info").mkdir(parents=True)
    assert sync(repo)[0] == 0
    calls = [c for c in read(repo, "calls").splitlines() if c.startswith("uv ")]
    assert calls and all(c.startswith("uv sync --inexact --frozen --group tracing") for c in calls), calls


def test_new_lock_is_installed_indexed_and_measured_in_that_order(repo: Path) -> None:
    code, out = sync(repo)
    assert code == 0, out
    calls = [c for c in read(repo, "calls").splitlines() if "is-enabled" not in c and "--check" not in c]
    assert calls == [
        "systemctl --user stop jcodemunch-watch jdocmunch-watch",
        "uv sync --inexact --frozen",
        f"rebuild {repo}",
        "systemctl --user start jcodemunch-watch jdocmunch-watch",
        "bench run", "bench compare"]
    assert not (repo / "state/venv-sync-pending.json").exists()
    assert not (repo / "sent").exists()


def test_a_version_that_does_not_start_is_replaced_by_the_earlier_one(repo: Path) -> None:
    (repo / "new-is-broken").touch()
    code, out = sync(repo)
    assert code == 1
    assert read(repo, "installed") == "old\n"
    assert f"--no-deps jcodemunch-mcp @ {OLD}" in read(repo, "calls")
    assert "rebuild" not in read(repo, "calls")
    assert "boom" in read(repo, "sent") and "earlier versions are back in" in read(repo, "sent")
    assert "systemctl --user start" in read(repo, "calls"), "the watchers must come back"


@pytest.mark.parametrize("broken", ["rebuild-broken", "bench-broken", "watchers-broken"])
def test_an_unfinished_night_is_finished_by_the_next(repo: Path, broken: str) -> None:
    (repo / broken).touch()
    assert sync(repo)[0] == 1
    assert json.loads(read(repo, "state/venv-sync-pending.json")) == ["jcodemunch-mcp"]
    assert read(repo, "sent")
    (repo / broken).unlink()
    (repo / "calls").unlink()
    assert sync(repo)[0] == 0
    assert "rebuild" in read(repo, "calls") and "bench compare" in read(repo, "calls")
    assert not (repo / "state/venv-sync-pending.json").exists()


def test_a_server_still_broken_the_next_night_is_not_called_done(repo: Path) -> None:
    (repo / "installed").write_text("new\n")
    (repo / "new-is-broken").touch()
    (repo / "state/venv-sync-pending.json").write_text('["jcodemunch-mcp"]')
    assert sync(repo)[0] == 1
    assert "boom" in read(repo, "sent")
    assert (repo / "state/venv-sync-pending.json").exists()


@pytest.mark.parametrize("broken,said", [("check-broken", "no lockfile"), ("sync-broken", "no network")])
def test_a_failing_uv_is_reported(repo: Path, broken: str, said: str) -> None:
    (repo / broken).touch()
    assert sync(repo)[0] == 1
    assert said in read(repo, "sent")


def test_worse_search_is_reported_but_the_run_is_done(repo: Path) -> None:
    (repo / "recall-worse").touch()
    assert sync(repo)[0] == 0
    assert "below its limit" in read(repo, "sent")


def test_an_uncommitted_lock_is_left_alone(repo: Path) -> None:
    (repo / "uv.lock").write_text("someone is editing\n")
    code, out = sync(repo)
    assert code == 0 and "skipped" in out
    assert not (repo / "calls").exists()


def test_another_branch_is_left_alone(repo: Path) -> None:
    subprocess.run(["git", "checkout", "-q", "-b", "work"], cwd=repo, check=True)
    code, out = sync(repo)
    assert code == 0 and "skipped" in out
    assert not (repo / "calls").exists()


def test_a_running_upgrade_is_not_disturbed(repo: Path) -> None:
    lock = repo.parent / "tmp/uncle-j-uv-upgrade.lock.d"
    lock.mkdir(parents=True)
    (repo / "locked-by-other").touch()
    code, out = sync(repo)
    assert code == 0 and "another upgrade" in out
    assert lock.is_dir() and not (repo / "calls").exists()


def test_the_lock_is_the_one_session_start_takes() -> None:
    autofix = (SCRIPT.parent / "session-start-autofix.sh").read_text()
    assert "/uncle-j-uv-upgrade.lock.d" in autofix


def test_the_installer_registers_the_job_before_the_nightly_index() -> None:
    install = (SCRIPT.parents[1] / "install.sh").read_text()
    assert '"uncle-j-venv-sync|20 0 * * * ' in install
    assert '"uncle-j-jcodemunch-reindex|0 1 * * * ' in install
