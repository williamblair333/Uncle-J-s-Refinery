import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "worktree_cleanup.py"
sys.path.insert(0, str(SCRIPT.parent))
import worktree_cleanup


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], check=True, capture_output=True, text=True,
    ).stdout


RUN_WITH_EMPTY_PROC = (
    "import sys; sys.path.insert(0, sys.argv[1]); import worktree_cleanup as w; "
    "sys.exit(w.main(sys.argv[3:], proc_root=sys.argv[2]))"
)


def cleanup(repo, *args, proc_root=None):
    # The real /proc holds other users' sessions on a dev host (agent), which would make
    # --apply refuse; tests pass an empty proc root unless they build their own.
    import tempfile
    proc_root = proc_root or tempfile.mkdtemp(prefix="empty-proc-")
    return subprocess.run(
        [sys.executable, "-c", RUN_WITH_EMPTY_PROC, str(SCRIPT.parent), proc_root,
         "--repo", str(repo), *args],
        capture_output=True, text=True,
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
    git(repo, "commit", "--allow-empty", "-m", "Advance main")
    git(repo, "push", "origin", "main")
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
    git(paths["clean"], "reset", "--hard", "origin/main")
    git(paths["clean"], "commit", "--allow-empty", "-m", "Merged on origin only")
    git(paths["clean"], "commit", "--allow-empty", "-m", "Ahead on origin")
    git(repo, "push", "origin", "qf/clean:main")
    git(paths["clean"], "reset", "--hard", "HEAD~1")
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


def test_live_sessions_and_apply_recheck(checkout, tmp_path, capsys, monkeypatch):
    repo, paths = checkout
    fake_proc = tmp_path / "proc"
    (fake_proc / "101").mkdir(parents=True)
    (fake_proc / "101" / "cwd").symlink_to(paths["clean"])
    sub = paths["leftovers"] / "sub"
    sub.mkdir()
    (fake_proc / "202").mkdir()
    (fake_proc / "202" / "cwd").symlink_to(sub)
    (fake_proc / "303").mkdir()
    (fake_proc / "303" / "cwd").write_text("not a symlink")
    (fake_proc / "404").mkdir()

    rc = worktree_cleanup.main(["--repo", str(repo)], proc_root=str(fake_proc))
    assert rc == 0
    out = capsys.readouterr().out
    assert f"KEEP {paths['clean']} qf/clean in use by pid 101" in out
    assert f"KEEP {paths['leftovers']} qf/leftovers in use by pid 202" in out

    fake_proc2 = tmp_path / "proc2"
    fake_proc2.mkdir()
    real_remove = worktree_cleanup.remove_worktree

    def remove_and_occupy(r, path, exclusions):
        if Path(path) == paths["clean"]:
            (fake_proc2 / "505").mkdir(exist_ok=True)
            (fake_proc2 / "505" / "cwd").symlink_to(paths["leftovers"])
        return real_remove(r, path, exclusions)

    monkeypatch.setattr(worktree_cleanup, "remove_worktree", remove_and_occupy)
    rc = worktree_cleanup.main(["--repo", str(repo), "--apply"], proc_root=str(fake_proc2))
    assert rc == 1
    captured = capsys.readouterr()
    assert not paths["clean"].exists()
    assert paths["leftovers"].is_dir()
    assert "in use by pid 505" in captured.err


@pytest.mark.parametrize("uid,refused", [(4242, True), (1002, True), (0, False), (999, False), (65534, False)])
def test_apply_refuses_when_other_users_processes_cant_be_inspected(checkout, tmp_path, capsys, uid, refused):
    # Since the Stage 1 cutover agent sessions run as another user, whose /proc/PID/cwd this
    # user can't read: their worktrees would look unused. /proc/PID/status stays readable.
    repo, paths = checkout
    fake_proc = tmp_path / "proc"
    (fake_proc / "777").mkdir(parents=True)
    (fake_proc / "777" / "cwd").write_text("unreadable stand-in")  # readlink fails, not ENOENT
    (fake_proc / "777" / "status").write_text(f"Name:\tclaude\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")

    assert worktree_cleanup.main(["--repo", str(repo)], proc_root=str(fake_proc)) == 0
    out = capsys.readouterr().out
    assert ("processes of other users can't be inspected" in out) == refused

    rc = worktree_cleanup.main(["--repo", str(repo), "--apply"], proc_root=str(fake_proc))
    if refused:
        assert rc == 2
        assert paths["clean"].is_dir() and paths["leftovers"].is_dir()
    else:
        assert not paths["clean"].exists()


def test_fresh_worktree_kept(checkout, tmp_path):
    repo, _ = checkout
    fresh = tmp_path / "worktrees" / "fresh"
    git(repo, "worktree", "add", "-b", "qf/fresh", fresh, "origin/main")
    result = cleanup(repo)
    assert result.returncode == 0, result.stderr
    assert f"KEEP {fresh} qf/fresh no commits beyond base" in result.stdout


def test_ignored_files_and_real_venv_dir_kept(checkout):
    repo, paths = checkout
    exclude_file = repo / ".git" / "info" / "exclude"
    exclude_file.write_text("secret.txt\n.venv/\n")
    (paths["clean"] / "secret.txt").write_text("excluded")
    venv_dir = paths["detached"] / ".venv"
    venv_dir.mkdir()
    (venv_dir / "pyvenv.cfg").write_text("real venv dir")

    result = cleanup(repo)
    assert result.returncode == 0, result.stderr
    assert f"KEEP {paths['clean']} qf/clean dirty" in result.stdout
    assert f"KEEP {paths['detached']} (detached) dirty" in result.stdout
    assert f"REMOVE {paths['leftovers']} qf/leftovers merged" in result.stdout


def test_python_caches_do_not_count_but_state_logs_do(checkout):
    # Live dry run (2026-12-06): 97 of 101 worktrees were "dirty" only from __pycache__,
    # .pytest_cache and a .venv-memweave link. Those regenerate; state/ logs are records.
    repo, paths = checkout
    (repo / ".git" / "info" / "exclude").write_text("__pycache__/\n*.pyc\n.pytest_cache/\nstate/\n")
    for name in ("clean", "leftovers"):
        cache = paths[name] / "scripts" / "__pycache__"
        cache.mkdir(parents=True)
        (cache / "x.cpython-312.pyc").write_bytes(b"\0")
        (paths[name] / ".pytest_cache").mkdir()
        (paths[name] / ".pytest_cache" / "README.md").write_text("cache")
        (paths[name] / ".venv-memweave").symlink_to(paths[name])
    (paths["leftovers"] / "state").mkdir()
    (paths["leftovers"] / "state" / "delegate.jsonl").write_text("{}\n")

    result = cleanup(repo)
    assert result.returncode == 0, result.stderr
    assert f"REMOVE {paths['clean']} qf/clean merged" in result.stdout
    assert f"KEEP {paths['leftovers']} qf/leftovers dirty" in result.stdout


def test_cache_path_through_a_symlink_counts_as_dirty(checkout, tmp_path):
    repo, paths = checkout
    (repo / ".git" / "info" / "exclude").write_text("__pycache__/\n")
    outside = tmp_path / "outside-cache"
    outside.mkdir()
    (outside / "keep.pyc").write_bytes(b"\0")
    (paths["clean"] / "__pycache__").symlink_to(outside)

    result = cleanup(repo)
    assert f"KEEP {paths['clean']} qf/clean dirty" in result.stdout


def test_base_must_start_with_origin(checkout):
    repo, _ = checkout
    result = cleanup(repo, "--base", "main")
    assert result.returncode == 2
    assert "origin/" in result.stderr
