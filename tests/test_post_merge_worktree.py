"""Tests for linked-worktree early exit in scripts/post-merge-hook.sh."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

HOOK_SRC = Path(__file__).resolve().parent.parent / "scripts" / "post-merge-hook.sh"


def _make_env(tmp_path: Path, *, force: bool = False) -> dict[str, str]:
    """Build an isolated subprocess environment with no user git config or Telegram vars."""
    empty_gitconfig = tmp_path / "empty_gitconfig"
    if not empty_gitconfig.exists():
        empty_gitconfig.write_text("", encoding="utf-8")

    env = {k: v for k, v in os.environ.items() if not k.startswith("TELEGRAM_")}
    env["HOME"] = str(tmp_path)
    env["GIT_CONFIG_GLOBAL"] = str(empty_gitconfig)
    env.pop("QF_POSTMERGE_FORCE", None)
    if force:
        env["QF_POSTMERGE_FORCE"] = "1"
    return env


def _git(
    cwd: Path,
    *args: str,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    """Run a git command in cwd and assert it succeeds."""
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def _setup_repo(tmp_path: Path, env: dict[str, str]) -> tuple[Path, Path]:
    """Create a fresh 'main' git repo with fake indexers and symlinked post-merge hook."""
    main = tmp_path / "main"
    main.mkdir()
    calls_file = tmp_path / "calls.log"

    _git(main, "init", "-b", "main", env=env)
    _git(main, "config", "user.name", "Test User", env=env)
    _git(main, "config", "user.email", "test@example.com", env=env)

    scripts_dir = main / "scripts"
    scripts_dir.mkdir()
    hook_dst = scripts_dir / "post-merge-hook.sh"
    shutil.copy2(HOOK_SRC, hook_dst)
    hook_dst.chmod(0o755)

    jdoc = main / ".venv" / "bin" / "jdocmunch-mcp"
    jdoc.parent.mkdir(parents=True)
    jdoc.write_text(
        f"#!/usr/bin/env bash\nprintf 'jdoc %s\\n' \"$*\" >> '{calls_file}'\n",
        encoding="utf-8",
    )
    jdoc.chmod(0o755)

    jcode = scripts_dir / "jcodemunch-reindex.sh"
    jcode.write_text(
        f"#!/usr/bin/env bash\nprintf 'jcode\\n' >> '{calls_file}'\n",
        encoding="utf-8",
    )
    jcode.chmod(0o755)

    hooks_dir = main / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    (hooks_dir / "post-merge").symlink_to(hook_dst)

    (main / "README.md").write_text("# Main\n", encoding="utf-8")
    _git(main, "add", "README.md", "scripts/post-merge-hook.sh", "scripts/jcodemunch-reindex.sh", env=env)
    _git(main, "commit", "-m", "initial commit", env=env)

    return main, calls_file


def test_main_checkout_runs_indexers(tmp_path: Path) -> None:
    """Merging in the main checkout runs both jdocmunch and jcodemunch indexers."""
    env = _make_env(tmp_path)
    main, calls_file = _setup_repo(tmp_path, env)

    _git(main, "checkout", "-b", "side", env=env)
    (main / "notes.md").write_text("hello\n", encoding="utf-8")
    (main / "app.py").write_text("print('hi')\n", encoding="utf-8")
    _git(main, "add", "notes.md", "app.py", env=env)
    _git(main, "commit", "-m", "add md and py", env=env)

    _git(main, "checkout", "main", env=env)
    merge_res = _git(main, "merge", "--no-ff", "--no-edit", "side", env=env)
    assert merge_res.returncode == 0

    calls = calls_file.read_text(encoding="utf-8")
    assert "jdoc " in calls
    assert "jcode" in calls


def test_linked_worktree_skips_hook(tmp_path: Path) -> None:
    """Merging in a linked worktree skips re-indexing and logs the skip."""
    env = _make_env(tmp_path)
    main, calls_file = _setup_repo(tmp_path, env)

    wt = tmp_path / "wt"
    _git(main, "worktree", "add", str(wt), "-b", "wt-branch", env=env)

    _git(wt, "checkout", "-b", "wt-side", env=env)
    (wt / "notes.md").write_text("worktree change\n", encoding="utf-8")
    _git(wt, "add", "notes.md", env=env)
    _git(wt, "commit", "-m", "add md in worktree", env=env)

    _git(wt, "checkout", "wt-branch", env=env)
    merge_res = _git(wt, "merge", "--no-ff", "--no-edit", "wt-side", env=env)
    assert merge_res.returncode == 0

    assert not calls_file.exists() or calls_file.read_text(encoding="utf-8") == ""

    log_text = (main / "state" / "post-merge.log").read_text(encoding="utf-8")
    assert "linked worktree" in log_text
    assert "skipped" in log_text


def test_linked_worktree_force_runs_hook(tmp_path: Path) -> None:
    """Setting QF_POSTMERGE_FORCE=1 overrides the linked-worktree skip."""
    env = _make_env(tmp_path)
    main, calls_file = _setup_repo(tmp_path, env)

    wt = tmp_path / "wt"
    _git(main, "worktree", "add", str(wt), "-b", "wt-branch", env=env)

    _git(wt, "checkout", "-b", "wt-side", env=env)
    (wt / "notes.md").write_text("forced worktree change\n", encoding="utf-8")
    _git(wt, "add", "notes.md", env=env)
    _git(wt, "commit", "-m", "add md in worktree", env=env)

    _git(wt, "checkout", "wt-branch", env=env)
    force_env = _make_env(tmp_path, force=True)
    merge_res = _git(wt, "merge", "--no-ff", "--no-edit", "wt-side", env=force_env)
    assert merge_res.returncode == 0

    calls = calls_file.read_text(encoding="utf-8")
    assert "jdoc " in calls
