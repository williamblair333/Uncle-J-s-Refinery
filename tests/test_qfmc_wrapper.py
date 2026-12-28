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
TEMPLATE_REL = "scripts/qf_merge/qfmc-wrapper.sh"
EXPECTED_MANIFEST_FILES = (
    "config/qf-drift-repos.txt",
    "config/qf-gate-contexts.txt",
    "config/qf-oauth-client.txt",
    "scripts/qf_merge/deploy/qf-merge.service",
    "scripts/qf_merge/oauth_login.py",
    "scripts/qf_merge/deploy/qf-merge.timer",
    "scripts/qf_merge/qf_merge.py",
    "scripts/qf_merge/qfmc.py",
    "scripts/qf_merge/regent.py",
)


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
    for rel in (*EXPECTED_MANIFEST_FILES, TEMPLATE_REL):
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
    bill_line = "[[ $(/usr/bin/id -un) == bill ]] || exit 1"
    log_line = "log=/home/bill/.local/state/quality-framework/william-run.log"
    assert bill_line in text
    assert log_line in text
    text = text.replace(bill_line, f"[[ $(/usr/bin/id -un) == {user} ]] || exit 1", 1)
    text = text.replace(log_line, f"log={log_path}", 1)
    wrapper = repo.parent / "qfmc"
    wrapper.write_text(text, encoding="utf-8")
    wrapper.chmod(0o700)
    return wrapper


def _run_wrapper(wrapper: Path, *args: str) -> subprocess.CompletedProcess[str]:
    cli_args = args if args else ("check",)
    return subprocess.run(
        ["bash", str(wrapper), *cli_args],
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


def test_manifest_files_matches_expected_list() -> None:
    assert tuple(make_qfmc.MANIFEST_FILES) == EXPECTED_MANIFEST_FILES


def test_make_qfmc_uses_in_repo_template(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    (repo / TEMPLATE_REL).unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "remove template")

    proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert proc.stdout == ""
    assert "template" in proc.stderr.lower()


def test_make_qfmc_requires_unique_placeholders(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    template_path = repo / TEMPLATE_REL
    original = template_path.read_text(encoding="utf-8")

    template_path.write_text(original.replace("@HEAD@", "missing"), encoding="utf-8")
    _git(repo, "add", TEMPLATE_REL)
    _git(repo, "commit", "-m", "drop head placeholder")
    proc_missing = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc_missing.returncode == 1
    assert proc_missing.stdout == ""
    assert "@HEAD@" in proc_missing.stderr

    template_path.write_text(original + "\n# @HEAD@\n", encoding="utf-8")
    _git(repo, "add", TEMPLATE_REL)
    _git(repo, "commit", "-m", "duplicate head placeholder")
    proc_dup = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc_dup.returncode == 1
    assert proc_dup.stdout == ""
    assert "@HEAD@" in proc_dup.stderr


def test_each_manifest_file_modified_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    for rel in EXPECTED_MANIFEST_FILES:
        target = repo / rel
        original = target.read_bytes()
        target.write_bytes(original + b"\n# tampered\n")
        res = _run_wrapper(wrapper)
        target.write_bytes(original)
        assert res.returncode != 0
        assert "OK\n" not in res.stdout
        assert "QFMC checkout mismatch:" in res.stdout
        assert rel in res.stdout
        assert "=== DONE QFMC rc=1 (failed)" in res.stdout


def test_manifest_file_missing_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    (repo / "scripts/qf_merge/qf_merge.py").unlink()
    res = _run_wrapper(wrapper)
    assert res.returncode != 0
    assert "OK\n" not in res.stdout
    assert "QFMC checkout mismatch:" in res.stdout
    assert "scripts/qf_merge/qf_merge.py" in res.stdout
    assert "=== DONE QFMC rc=1 (failed)" in res.stdout


def test_qfmc_script_hash_mismatch_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    text = wrapper.read_text(encoding="utf-8")
    lines = text.splitlines()
    replaced = False
    for i, line in enumerate(lines):
        if line.startswith("if hashlib.sha256(data).hexdigest() != "):
            lines[i] = f'if hashlib.sha256(data).hexdigest() != "{"0" * 64}":'
            replaced = True
            break
    assert replaced
    wrapper.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = _run_wrapper(wrapper)
    assert res.returncode != 0
    assert "OK\n" not in res.stdout
    assert "QFMC hash mismatch" in res.stdout
    assert "=== DONE QFMC rc=1 (failed)" in res.stdout


def test_wrapper_bad_and_extra_cli_args_exit_2(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    bad = _run_wrapper(wrapper, "bogus")
    assert bad.returncode == 2
    assert "OK\n" not in bad.stdout

    extra = _run_wrapper(wrapper, "check", "extra")
    assert extra.returncode == 2
    assert "OK\n" not in extra.stdout


def test_make_qfmc_from_subdirectory_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)

    proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo / "scripts/qf_merge",
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert proc.stdout == ""
    assert "repository root" in proc.stderr.lower()


def test_make_qfmc_refuses_modified_tracked_and_ignored_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)

    tracked = repo / "scripts/qf_merge/qf_merge.py"
    original = tracked.read_text(encoding="utf-8")
    tracked.write_text(original + "\n# modified\n", encoding="utf-8")
    mod_proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert mod_proc.returncode == 1
    assert mod_proc.stdout == ""
    assert "dirty" in mod_proc.stderr.lower()
    tracked.write_text(original, encoding="utf-8")

    (repo / ".gitignore").write_text("*.ignored\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-m", "add gitignore")
    (repo / "secret.ignored").write_text("ignored\n", encoding="utf-8")
    ign_proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert ign_proc.returncode == 1
    assert ign_proc.stdout == ""
    assert "dirty" in ign_proc.stderr.lower()


def test_make_qfmc_extra_args_exit_2(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)

    proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC), "extra"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert proc.stdout == ""


def test_core_worktree_pointing_elsewhere_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    other_worktree = tmp_path / "other"
    other_worktree.mkdir()
    _git(repo, "config", "core.worktree", str(other_worktree))

    build_proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert build_proc.returncode == 1
    assert build_proc.stdout == ""

    res = _run_wrapper(wrapper)
    assert res.returncode != 0
    assert "OK\n" not in res.stdout
    assert "QFMC checkout mismatch: toplevel" in res.stdout
    assert "=== DONE QFMC rc=1 (failed)" in res.stdout


def test_skip_worktree_file_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    log_path = tmp_path / "state/run.log"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, log_path)

    _git(repo, "update-index", "--skip-worktree", "scripts/qf_merge/qf_merge.py")

    build_proc = subprocess.run(
        [sys.executable, str(MAKE_QFMC)],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert build_proc.returncode == 1
    assert build_proc.stdout == ""
    assert "skip-worktree" in build_proc.stderr.lower()

    res = _run_wrapper(wrapper)
    assert res.returncode != 0
    assert "OK\n" not in res.stdout
    assert "QFMC checkout mismatch: flagged" in res.stdout
    assert "scripts/qf_merge/qf_merge.py" in res.stdout
    assert "=== DONE QFMC rc=1 (failed)" in res.stdout


def test_wrapper_passes_every_qfmc_mode(tmp_path: Path) -> None:
    # 12-19: probe and enable-timer joined qfmc; a wrapper still listing only apply|check|rollback answers rc 2.
    import ast
    import re

    tree = ast.parse((REPO_ROOT / "scripts/qf_merge/qfmc.py").read_text(encoding="utf-8"))
    choices = next(kw.value for node in ast.walk(tree) if isinstance(node, ast.Call)
                   for kw in node.keywords if kw.arg == "choices")
    modes = [elt.value for elt in choices.elts]
    template = (REPO_ROOT / TEMPLATE_REL).read_text(encoding="utf-8")
    listed = re.search(r'case "\$\{1-apply\}" in ([^)]*)\)', template).group(1).split("|")
    assert sorted(listed) == sorted(modes)

    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    wrapper = _build_wrapper(repo, tmp_path / "state/run.log")
    for mode in modes:
        res = _run_wrapper(wrapper, mode)
        assert res.returncode == 0 and "OK\n" in res.stdout, (mode, res.stdout + res.stderr)
