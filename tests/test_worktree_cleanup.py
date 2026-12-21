import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "worktree_cleanup.py"
sys.path.insert(0, str(SCRIPT.parent))
import worktree_cleanup


@pytest.fixture(autouse=True)
def temporary_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], check=True, capture_output=True, text=True,
    ).stdout


RUN_WITH_EMPTY_PROC = (
    "import sys; sys.path.insert(0, sys.argv[1]); import worktree_cleanup as w; "
    "w.os.geteuid = lambda: 1000; "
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
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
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


def test_launcher_pins(checkout, tmp_path):
    repo, paths = checkout
    (tmp_path / "qfdir").mkdir()
    (tmp_path / "qfbg").write_text(
        f'root = pathlib.Path("{paths["detached"]}")\n{paths["clean"]}2\n'
        f'{paths["leftovers"]}/scripts/x'
    )
    result = cleanup(repo, "--apply")
    assert result.returncode == 0, result.stderr
    assert f"KEEP {paths['detached']} (detached) pinned by qfbg sha=" in result.stdout
    assert f"KEEP {paths['leftovers']} qf/leftovers pinned by qfbg" in result.stdout
    assert paths["detached"].exists() and paths["leftovers"].exists()
    assert not paths["clean"].exists()


def test_pin_globs_and_alias(checkout, tmp_path):
    repo, paths = checkout
    alias = tmp_path / "alias"
    alias.symlink_to(paths["clean"])
    (tmp_path / "one").write_text(str(alias / "scripts"))
    (tmp_path / "two").write_text(str(paths["clean"]))
    result = cleanup(repo, "--pins", str(tmp_path / "two"), "--pins", str(tmp_path / "o*"))
    assert "qf/clean pinned by one, two sha=" in result.stdout


def test_pin_read_limit(checkout, tmp_path):
    repo, paths = checkout
    (tmp_path / "qfbig").write_bytes(b" " * (1024 * 1024) + os.fsencode(paths["clean"]))
    result = cleanup(repo)
    assert f"REMOVE {paths['clean']} qf/clean merged" in result.stdout


def test_unreadable_pin(checkout, tmp_path, monkeypatch, capsys):
    repo, _ = checkout
    pin = tmp_path / "qfblocked"
    pin.touch()
    original = Path.open

    def deny(path, *args, **kwargs):
        if path == pin:
            raise PermissionError("denied")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny)
    before = git(repo, "worktree", "list", "--porcelain")
    args = ["--repo", str(repo)]
    assert worktree_cleanup.main(args, proc_root=tmp_path) == 0
    captured = capsys.readouterr()
    assert "WARNING" in captured.out + captured.err and str(pin) in captured.out + captured.err
    assert worktree_cleanup.main(args + ["--apply"], proc_root=tmp_path) != 0
    assert str(pin) in capsys.readouterr().err
    assert git(repo, "worktree", "list", "--porcelain") == before


def test_apply_without_pins(checkout):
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
            (tmp_path / "qflate").write_text(str(paths["detached"]))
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
    assert paths["detached"].is_dir()
    assert "pinned by qflate" in captured.err


# A second login user, never the one running the tests (the agent account is uid 1002 itself).
OTHER_UID = 1002 if os.getuid() != 1002 else 1003


@pytest.mark.parametrize("uid,refused", [(4242, True), (OTHER_UID, True), (0, False), (999, False), (65534, False)])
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


def mock_git_dir_owner(monkeypatch, git_dir, uid):
    real_stat = os.stat

    def stat(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if path == git_dir:
            fields = list(result)
            fields[4] = uid
            return os.stat_result(fields)
        return result

    monkeypatch.setattr(os, "stat", stat)


@pytest.mark.parametrize("entry,euid", [("main", 0), ("linked", 0), ("main", 1000)])
def test_git_identity_for_apply(checkout, tmp_path, monkeypatch, entry, euid):
    repo, paths = checkout
    selected = repo if entry == "main" else paths["dirty"]
    if entry == "linked":
        git_dir = repo / ".git" / "worktrees" / "dirty"
        (selected / ".git").write_text(f"gitdir: {os.path.relpath(git_dir, selected)}\n")
        mock_git_dir_owner(monkeypatch, git_dir, 0)
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    home = tmp_path / "owner-home"
    home.mkdir()
    (home / "qfbg").write_text(str(paths["detached"]))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(os, "geteuid", lambda: euid)
    mock_git_dir_owner(monkeypatch, repo / ".git", 4242)
    owner = SimpleNamespace(pw_gid=4343, pw_dir=str(home))
    monkeypatch.setattr("pwd.getpwuid", {4242: owner}.__getitem__)
    monkeypatch.setattr(os, "chown", lambda *args: None)
    real_run = subprocess.run
    git_calls = []

    def run(command, **kwargs):
        if command[0] == "git":
            git_calls.append((command[4:], kwargs.copy()))
        # Execute in the test account after recording the requested credentials.
        for option in ("user", "group", "extra_groups"):
            kwargs.pop(option, None)
        return real_run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    assert worktree_cleanup.main(
        ["--repo", str(selected), "--apply"], proc_root=proc_root,
    ) == 0
    assert {"rev-parse", "fetch", "worktree", "status", "merge-base", "for-each-ref",
            "branch", "config", "-c"} <= {args[0] for args, _ in git_calls}
    assert paths["detached"].exists() == (euid == 0)
    for _, kwargs in git_calls:
        if euid == 0:
            assert kwargs.get("user") == 4242
            assert kwargs["group"] == 4343
            assert kwargs["extra_groups"] == []
            assert kwargs["env"]["HOME"] == str(home)
        else:
            assert {"user", "group", "extra_groups", "env"}.isdisjoint(kwargs)


def test_refuses_root_owned_repo_before_git(tmp_path, monkeypatch, capsys):
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    mock_git_dir_owner(monkeypatch, git_dir, 0)

    def run(*args, **kwargs):
        pytest.fail("ran a subprocess for a root-owned repository")

    monkeypatch.setattr(subprocess, "run", run)
    assert worktree_cleanup.main(["--repo", str(tmp_path), "--apply"]) == 2
    assert capsys.readouterr().err.strip() == "repository is owned by root; refusing to run git as root"
