import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "worktree_cleanup.py"


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], check=True, capture_output=True, text=True,
    ).stdout


def cleanup(repo, *args):
    return subprocess.run(
        [sys.executable, SCRIPT, "--repo", repo, *args], capture_output=True, text=True,
    )


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "--initial-branch=main", origin)
    repo = tmp_path / "checkout"
    git(tmp_path, "clone", origin, repo)
    git(repo, "config", "user.name", "Cleanup Test")
    git(repo, "config", "user.email", "cleanup@example.test")
    git(repo, "commit", "--allow-empty", "-m", "Initial")
    git(repo, "push", "-u", "origin", "main")

    paths = {}
    for name in ("clean", "dirty", "unmerged", "locked", "leftovers", "detached"):
        path = tmp_path / "worktrees" / name
        paths[name] = path
        if name == "detached":
            git(repo, "worktree", "add", "--detach", path)
        else:
            git(repo, "worktree", "add", "-b", f"qf/{name}", path)
    (paths["dirty"] / ".venv").write_text("A regular file must be kept.")
    git(paths["unmerged"], "commit", "--allow-empty", "-m", "Unmerged")
    git(repo, "worktree", "lock", paths["locked"])
    (paths["leftovers"] / ".venv").symlink_to(repo / ".venv")
    gate = paths["leftovers"] / ".first-run-gate"
    gate.mkdir()
    (gate / "result").write_text("Cleanup fixture")
    return repo, paths


def test_dry_run(checkout):
    repo, paths = checkout
    before = git(repo, "worktree", "list", "--porcelain")
    result = cleanup(repo)
    assert result.returncode == 0, result.stderr
    for name, branch, decision in (
        ("clean", "qf/clean", "REMOVE"),
        ("dirty", "qf/dirty", "KEEP"),
        ("unmerged", "qf/unmerged", "KEEP"),
        ("locked", "qf/locked", "KEEP"),
        ("leftovers", "qf/leftovers", "REMOVE"),
        ("detached", "(detached)", "REMOVE"),
    ):
        assert f"{decision} {paths[name]} {branch} " in result.stdout
    for name in ("dirty", "unmerged", "locked"):
        assert f"qf/{name} {name} sha=" in result.stdout
    assert f"KEEP {repo} main main sha=" in result.stdout
    tip = git(repo, "rev-parse", "qf/clean").strip()
    assert f"qf/clean merged sha={tip}" in result.stdout
    assert "Summary: 4 KEEP, 3 REMOVE" in result.stdout
    assert git(repo, "worktree", "list", "--porcelain") == before
    assert (paths["leftovers"] / ".venv").is_symlink()
    assert (paths["leftovers"] / ".first-run-gate" / "result").is_file()

    from_linked = cleanup(paths["clean"])
    assert from_linked.returncode == 0, from_linked.stderr
    assert f"KEEP {paths['clean']} qf/clean current checkout" in from_linked.stdout


def test_apply(checkout):
    repo, paths = checkout
    result = cleanup(repo, "--apply")
    assert result.returncode == 0, result.stdout + result.stderr
    remaining = git(repo, "worktree", "list", "--porcelain")
    for name in ("clean", "leftovers", "detached"):
        assert not paths[name].exists()
        assert f"worktree {paths[name]}\n" not in remaining
    for name in ("dirty", "unmerged", "locked"):
        assert paths[name].is_dir()
        assert f"worktree {paths[name]}\n" in remaining
    assert git(repo, "branch", "--format=%(refname:short)").splitlines() == [
        "main", "qf/dirty", "qf/locked", "qf/unmerged",
    ]


def test_fetch_failure_preserves_worktrees(checkout):
    repo, _ = checkout
    before = git(repo, "worktree", "list", "--porcelain")
    branches = git(repo, "branch", "--format=%(refname)")
    git(repo, "remote", "set-url", "origin", repo.parent / "missing.git")
    result = cleanup(repo, "--apply")
    assert result.returncode == 1
    assert git(repo, "worktree", "list", "--porcelain") == before
    assert git(repo, "branch", "--format=%(refname)") == branches


def test_apply_keeps_branch_when_safe_delete_refuses(checkout):
    repo, paths = checkout
    git(paths["clean"], "commit", "--allow-empty", "-m", "Merged on origin only")
    git(repo, "push", "origin", "qf/clean:main")
    result = cleanup(repo, "--apply")
    assert result.returncode == 1
    assert "Kept branch qf/clean:" in result.stderr
    assert git(repo, "branch", "--list", "qf/clean").strip() == "qf/clean"
    for name in ("clean", "leftovers", "detached"):
        assert not paths[name].exists()


def test_gone_upstream_still_requires_ancestry(checkout):
    repo, paths = checkout
    for name in ("clean", "unmerged"):
        branch = f"qf/{name}"
        git(repo, "push", "-u", "origin", branch)
        git(repo, "push", "origin", "--delete", branch)

    result = cleanup(repo)
    assert result.returncode == 0, result.stderr
    assert f"REMOVE {paths['clean']} qf/clean merged, upstream gone" in result.stdout
    assert f"KEEP {paths['unmerged']} qf/unmerged unmerged" in result.stdout
