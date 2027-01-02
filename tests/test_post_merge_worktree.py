"""Tests for linked-worktree early exit in scripts/post-merge-hook.sh."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

HOOK_SRC = Path(__file__).resolve().parent.parent / "scripts" / "post-merge-hook.sh"
DOCS_LIB = HOOK_SRC.parent / "lib" / "jdocmunch-index-local.sh"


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
    (scripts_dir / "lib").mkdir()
    shutil.copy2(DOCS_LIB, scripts_dir / "lib")

    jdoc = main / ".venv" / "bin" / "jdocmunch-mcp"
    jdoc.parent.mkdir(parents=True)
    jdoc.write_text(
        f"#!/usr/bin/env bash\nprintf 'jdoc %s\\n' \"$*\" >> '{calls_file}'\n"
        'echo "{\\"success\\": ${JDOC_SUCCESS:-true}}"\n',   # the real one exits 0 either way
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


def _merge_code_only(tmp_path: Path, env: dict[str, str]) -> tuple[Path, str, str]:
    """Merge a branch without a .md file; return the repo, the indexer calls and the hook's log."""
    main, calls_file = _setup_repo(tmp_path, env)
    _git(main, "checkout", "-b", "side", env=env)
    (main / "app.py").write_text("print('hi')\n", encoding="utf-8")
    _git(main, "add", "app.py", env=env)
    _git(main, "commit", "-m", "add py", env=env)
    _git(main, "checkout", "main", env=env)
    _git(main, "merge", "--no-ff", "--no-edit", "side", env=env)
    log = (main / "state" / "post-merge.log").read_text(encoding="utf-8")
    return main, calls_file.read_text(encoding="utf-8"), log


def test_docs_index_follows_a_merge_without_markdown(tmp_path: Path) -> None:
    """The index carries the commit it was built at, so skipping it left it behind HEAD."""
    main, calls, log = _merge_code_only(tmp_path, _make_env(tmp_path))
    assert f"jdoc index-local --path {main} --name main" in calls
    assert "jdocmunch re-index complete" in log


def test_failed_docs_index_is_logged_as_failed(tmp_path: Path) -> None:
    """jdocmunch says "success": false and exits 0; the hook used to log that as complete."""
    _, calls, log = _merge_code_only(tmp_path, {**_make_env(tmp_path), "JDOC_SUCCESS": "false"})
    assert "jdocmunch re-index failed" in log
    assert "jdocmunch re-index complete" not in log
    assert "jcode" in calls


def test_what_the_puller_has_to_do_is_shown_and_not_sent(tmp_path: Path) -> None:
    """Telegram is for what William has to do. These hints went there 76 times in December 2026."""
    env = _make_env(tmp_path) | {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "c"}
    main, _ = _setup_repo(tmp_path, env)
    (main / "lib").mkdir()
    (main / "lib" / "notify.sh").write_text(f"notify_send_text() {{ echo sent >> '{tmp_path}/sent'; }}\n", encoding="utf-8")
    (main / ".env").write_text("TELEGRAM_BOT_TOKEN=t\nTELEGRAM_CHAT_ID=c\n", encoding="utf-8")
    _git(main, "checkout", "-b", "side", env=env)
    (main / "install.sh").write_text("echo hi\n", encoding="utf-8")
    _git(main, "add", "install.sh", env=env)
    _git(main, "commit", "-m", "installer", env=env)
    _git(main, "checkout", "main", env=env)
    merged = _git(main, "merge", "--no-ff", "--no-edit", "side", env=env)
    hint = "install.sh updated — re-run ./install.sh"
    assert hint in merged.stdout + merged.stderr
    assert hint in (main / "state" / "post-merge.log").read_text(encoding="utf-8")
    assert not (tmp_path / "sent").exists()
