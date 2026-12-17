"""Tests for scripts/qf_merge/make_qfmc.py and scripts/qf_merge/qfmc-wrapper.sh."""
from __future__ import annotations

import getpass
from pathlib import Path
import shutil
import subprocess
import sys

from scripts.qf_merge import make_qfmc

REPO_ROOT = Path(__file__).resolve().parents[1]
MAKE_QFMC = REPO_ROOT / "scripts/qf_merge/make_qfmc.py"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _init_temp_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.invalid")
    for rel in make_qfmc.MANIFEST_FILES:
        dst = repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, dst)
    (repo / "scripts/qf_merge/qfmc.py").write_text('print("OK")\n', encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


def _build_wrapper(repo: Path, log_path: Path) -> Path:
    proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    user = getpass.getuser()
    text = proc.stdout
    bill_line = "[[ $(id -un) == bill ]] || exit 1"
    log_line = "log=/home/bill/.local/state/quality-framework/william-run.log"
    assert bill_line in text
    assert log_line in text
    text = text.replace(bill_line, f"[[ $(id -un) == {user} ]] || exit 1", 1)
    text = text.replace(log_line, f"log={log_path}", 1)
    wrapper = repo.parent / "qfmc"
    wrapper.write_text(text, encoding="utf-8")
    wrapper.chmod(0o700)
    return wrapper


def _run_wrapper(wrapper: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(wrapper), "check"],
        capture_output=True,
        text=True,
    )


def test_clean_checkout_runs_stub_qfmc(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    res = _run_wrapper(wrapper)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "=== START QFMC " in res.stdout
    assert "OK\n" in res.stdout
    assert "=== DONE QFMC rc=0 (ok)" in res.stdout
    log_text = log_path.read_text(encoding="utf-8")
    assert "=== START QFMC " in log_text
    assert "=== DONE QFMC rc=0 (ok)" in log_text


def test_modified_installed_file_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    target = repo / "scripts/qf_merge/qf_merge.py"
    target.write_text(target.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")

    res = _run_wrapper(wrapper)
    assert res.returncode != 0
    assert "OK\n" not in res.stdout
    assert "QFMC checkout mismatch:" in res.stdout
    assert "scripts/qf_merge/qf_merge.py" in res.stdout
    assert "=== DONE QFMC rc=1 (failed)" in res.stdout


def test_manifest_hash_mismatch_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    bad_digest = "0" * 64
    text = wrapper.read_text(encoding="utf-8")
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.endswith(" scripts/qf_merge/qf_merge.py"):
            lines[i] = f"{bad_digest} scripts/qf_merge/qf_merge.py"
            break
    wrapper.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = _run_wrapper(wrapper)
    assert res.returncode != 0
    assert "OK\n" not in res.stdout
    assert "QFMC checkout mismatch: scripts/qf_merge/qf_merge.py" in res.stdout
    assert "=== DONE QFMC rc=1 (failed)" in res.stdout


def test_untracked_and_ignored_files_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    (repo / ".gitignore").write_text("*.ignored\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-m", "add gitignore")
    wrapper = _build_wrapper(repo, log_path)

    untracked = repo / "untracked.txt"
    untracked.write_text("extra\n", encoding="utf-8")
    res_untracked = _run_wrapper(wrapper)
    assert res_untracked.returncode != 0
    assert "OK\n" not in res_untracked.stdout
    assert "QFMC checkout mismatch:" in res_untracked.stdout
    assert "untracked.txt" in res_untracked.stdout
    assert "=== DONE QFMC rc=1 (failed)" in res_untracked.stdout
    untracked.unlink()

    ignored = repo / "secret.ignored"
    ignored.write_text("extra\n", encoding="utf-8")
    res_ignored = _run_wrapper(wrapper)
    assert res_ignored.returncode != 0
    assert "OK\n" not in res_ignored.stdout
    assert "QFMC checkout mismatch:" in res_ignored.stdout
    assert "secret.ignored" in res_ignored.stdout
    assert "=== DONE QFMC rc=1 (failed)" in res_ignored.stdout


def test_head_moved_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    (repo / "README.txt").write_text("new commit\n", encoding="utf-8")
    _git(repo, "add", "README.txt")
    _git(repo, "commit", "-m", "advance head")

    res = _run_wrapper(wrapper)
    assert res.returncode != 0
    assert "OK\n" not in res.stdout
    assert "QFMC checkout mismatch: HEAD" in res.stdout
    assert "=== DONE QFMC rc=1 (failed)" in res.stdout


def test_make_qfmc_refuses_dirty_and_space_path(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    dirty_proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert dirty_proc.returncode != 0
    assert dirty_proc.stdout == ""
    assert "dirty" in dirty_proc.stderr.lower()

    space_repo = tmp_path / "repo with space"
    _init_temp_repo(space_repo)
    space_proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=space_repo,
        capture_output=True,
        text=True,
    )
    assert space_proc.returncode != 0
    assert space_proc.stdout == ""
    assert "unsafe" in space_proc.stderr.lower()
