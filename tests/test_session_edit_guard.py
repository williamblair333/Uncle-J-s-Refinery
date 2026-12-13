"""Tests for scripts/session_edit_guard.py."""
import io
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import session_edit_guard as g


def make_proc_entry(
    proc: Path,
    pid: int,
    parent_pid: int = 1,
    cmdline: bytes = b"claude\0--flag\0",
    cwd: Path | None = None,
) -> Path:
    pdir = proc / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "status").write_text(f"PPid:\t{parent_pid}\n")
    (pdir / "cmdline").write_bytes(cmdline)
    if cwd is not None:
        link = pdir / "cwd"
        if link.is_symlink() or link.exists():
            link.unlink()
        os.symlink(str(cwd), str(link))
    return pdir


def make_socket(sock_dir: Path, pid: int) -> Path:
    sock_dir.mkdir(parents=True, exist_ok=True)
    sock_path = sock_dir / f"{pid}.sock"
    sock_path.touch()
    return sock_path


def make_checkout(path: Path, is_worktree: bool = False) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git_target = path / ".git"
    if is_worktree:
        git_target.write_text("gitdir: /fake/path/.git/worktrees/wt\n")
    else:
        git_target.mkdir(parents=True, exist_ok=True)
        (git_target / "HEAD").write_text("ref: refs/heads/main\n")
    return path


@pytest.fixture(autouse=True)
def patch_log(monkeypatch, tmp_path):
    log_file = tmp_path / "fake-hook-blocks.log"
    monkeypatch.setattr(g, "LOG", log_file)


@pytest.fixture
def env(tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    sock_dir = tmp_path / "socks"
    sock_dir.mkdir()

    own_checkout = make_checkout(tmp_path / "own_repo")

    # Ancestor chain: me (100) -> claude_pid (10) -> init (1)
    claude_pid = 10
    me = 100
    make_proc_entry(proc, claude_pid, parent_pid=1, cmdline=b"claude\0--flag\0", cwd=own_checkout)
    make_socket(sock_dir, claude_pid)
    make_proc_entry(proc, me, parent_pid=claude_pid, cmdline=b"python3\0", cwd=own_checkout)

    return {
        "proc": proc,
        "sock_dir": sock_dir,
        "me": me,
        "claude_pid": claude_pid,
        "own_checkout": own_checkout,
        "tmp_path": tmp_path,
    }


def test_deny_edit_into_other_checkout_with_live_session(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    target_file = other_checkout / "file.py"
    target_file.touch()

    other_pid = 20
    make_proc_entry(proc, other_pid, parent_pid=1, cmdline=b"claude\0--flag\0", cwd=other_checkout)
    make_socket(sock_dir, other_pid)

    data = {"cwd": str(own_checkout), "tool_input": {"file_path": str(target_file)}}
    reason = g.decide(data, sock_dir, proc, me)
    assert reason is not None
    assert str(other_checkout.resolve()) in reason
    assert str(other_pid) in reason


def test_allow_edit_into_own_checkout_with_concurrent_session(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    own_checkout = env["own_checkout"]

    target_file = own_checkout / "file.py"
    target_file.touch()

    other_pid = 20
    make_proc_entry(proc, other_pid, parent_pid=1, cmdline=b"claude\0--flag\0", cwd=own_checkout)
    make_socket(sock_dir, other_pid)

    data = {"cwd": str(own_checkout), "tool_input": {"file_path": str(target_file)}}
    reason = g.decide(data, sock_dir, proc, me)
    assert reason is None


def test_allow_edit_into_other_checkout_without_live_session(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    target_file = other_checkout / "file.py"
    target_file.touch()

    data = {"cwd": str(own_checkout), "tool_input": {"file_path": str(target_file)}}
    reason = g.decide(data, sock_dir, proc, me)
    assert reason is None


def test_ancestor_claude_pid_never_counted_as_another_session(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    claude_pid = env["claude_pid"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    target_file = other_checkout / "file.py"
    target_file.touch()

    # Move the ancestor claude session's cwd to target checkout
    link = proc / str(claude_pid) / "cwd"
    link.unlink()
    os.symlink(str(other_checkout), str(link))

    data = {"cwd": str(own_checkout), "tool_input": {"file_path": str(target_file)}}
    reason = g.decide(data, sock_dir, proc, me)
    assert reason is None


def test_socket_with_non_claude_argv0_ignored(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    target_file = other_checkout / "file.py"
    target_file.touch()

    other_pid = 20
    make_proc_entry(proc, other_pid, parent_pid=1, cmdline=b"python3\0--script\0", cwd=other_checkout)
    make_socket(sock_dir, other_pid)

    data = {"cwd": str(own_checkout), "tool_input": {"file_path": str(target_file)}}
    reason = g.decide(data, sock_dir, proc, me)
    assert reason is None


def test_socket_with_missing_proc_entry_ignored(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    target_file = other_checkout / "file.py"
    target_file.touch()

    dead_pid = 20
    make_socket(sock_dir, dead_pid)

    data = {"cwd": str(own_checkout), "tool_input": {"file_path": str(target_file)}}
    reason = g.decide(data, sock_dir, proc, me)
    assert reason is None


def test_nested_worktree_is_own_checkout(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    tmp_path = env["tmp_path"]

    third_checkout = make_checkout(tmp_path / "third_repo")
    outer_checkout = make_checkout(tmp_path / "outer_repo")
    wt_checkout = make_checkout(outer_checkout / "nested_wt", is_worktree=True)

    file_in_wt = wt_checkout / "wt_file.py"
    file_in_wt.touch()
    file_in_outer = outer_checkout / "outer_file.py"
    file_in_outer.touch()

    # Session in outer repo, edit inside worktree -> allowed
    pid_outer = 20
    make_proc_entry(proc, pid_outer, parent_pid=1, cmdline=b"claude\0", cwd=outer_checkout)
    make_socket(sock_dir, pid_outer)

    data_wt = {"cwd": str(third_checkout), "tool_input": {"file_path": str(file_in_wt)}}
    reason = g.decide(data_wt, sock_dir, proc, me)
    assert reason is None

    # Session in worktree, edit in outer repo from third checkout -> only outer session matters
    pid_wt = 30
    make_proc_entry(proc, pid_wt, parent_pid=1, cmdline=b"claude\0", cwd=wt_checkout)
    make_socket(sock_dir, pid_wt)

    data_outer = {"cwd": str(third_checkout), "tool_input": {"file_path": str(file_in_outer)}}
    reason_outer = g.decide(data_outer, sock_dir, proc, me)
    assert reason_outer is not None
    # "pid N", not a bare N: the message also holds pytest's tmp path, and /tmp/pytest-of-USER/pytest-30x
    # contains "30" (2026-12-06: this failed locally while the pytest counter was 300-309).
    assert f"pid {pid_outer}" in reason_outer
    assert f"pid {pid_wt}" not in reason_outer

    (sock_dir / f"{pid_outer}.sock").unlink()
    reason_outer_alone = g.decide(data_outer, sock_dir, proc, me)
    assert reason_outer_alone is None


def test_allow_cross_session_edits_marker(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    target_file = other_checkout / "file.py"
    target_file.touch()

    other_pid = 20
    make_proc_entry(proc, other_pid, parent_pid=1, cmdline=b"claude\0", cwd=other_checkout)
    make_socket(sock_dir, other_pid)

    marker = other_checkout / ".claude" / "allow-cross-session-edits"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()

    data = {"cwd": str(own_checkout), "tool_input": {"file_path": str(target_file)}}
    reason = g.decide(data, sock_dir, proc, me)
    assert reason is None


def test_relative_file_path_resolved_against_data_cwd(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    target_file = other_checkout / "sub" / "file.py"
    target_file.parent.mkdir(parents=True, exist_ok=True)
    target_file.touch()

    other_pid = 20
    make_proc_entry(proc, other_pid, parent_pid=1, cmdline=b"claude\0", cwd=other_checkout)
    make_socket(sock_dir, other_pid)

    rel_path = os.path.relpath(target_file, own_checkout)
    data = {"cwd": str(own_checkout), "tool_input": {"file_path": rel_path}}
    reason = g.decide(data, sock_dir, proc, me)
    assert reason is not None
    assert str(other_checkout.resolve()) in reason
    assert str(other_pid) in reason


def test_notebook_path_checked_like_file_path(env):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    nb_file = other_checkout / "analysis.ipynb"
    nb_file.touch()

    other_pid = 20
    make_proc_entry(proc, other_pid, parent_pid=1, cmdline=b"claude\0", cwd=other_checkout)
    make_socket(sock_dir, other_pid)

    data = {"cwd": str(own_checkout), "tool_input": {"notebook_path": str(nb_file)}}
    reason = g.decide(data, sock_dir, proc, me)
    assert reason is not None
    assert str(other_checkout.resolve()) in reason
    assert str(other_pid) in reason


def test_main_cli_behavior(env, capsys):
    proc = env["proc"]
    sock_dir = env["sock_dir"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    target_file = other_checkout / "file.py"
    target_file.touch()

    other_pid = 20
    make_proc_entry(proc, other_pid, parent_pid=1, cmdline=b"claude\0", cwd=other_checkout)
    make_socket(sock_dir, other_pid)

    # Deny
    deny_payload = json.dumps({
        "cwd": str(own_checkout),
        "tool_name": "Edit",
        "tool_input": {"file_path": str(target_file)},
    })
    rc = g.main(io.StringIO(deny_payload), sock_dir=sock_dir, proc=proc, me=me)
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    out_obj = json.loads(captured.out)
    assert out_obj["hookSpecificOutput"]["permissionDecision"] == "deny"

    # Allow
    allow_payload = json.dumps({
        "cwd": str(own_checkout),
        "tool_name": "Edit",
        "tool_input": {"file_path": str(own_checkout / "file.py")},
    })
    rc = g.main(io.StringIO(allow_payload), sock_dir=sock_dir, proc=proc, me=me)
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""

    # Invalid JSON
    rc = g.main(io.StringIO("not valid json {"), sock_dir=sock_dir, proc=proc, me=me)
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_missing_socket_dir_allowed(env):
    proc = env["proc"]
    me = env["me"]
    own_checkout = env["own_checkout"]
    tmp_path = env["tmp_path"]

    other_checkout = make_checkout(tmp_path / "other_repo")
    target_file = other_checkout / "file.py"
    target_file.touch()

    missing_sock_dir = tmp_path / "nonexistent_socks"
    assert not missing_sock_dir.exists()

    data = {"cwd": str(own_checkout), "tool_input": {"file_path": str(target_file)}}
    reason = g.decide(data, missing_sock_dir, proc, me)
    assert reason is None


# ── tool-owner rule (2026-11-29) ─────────────────────────────────────────────
import subprocess  # noqa: E402


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


@pytest.fixture
def owner_repo(tmp_path):
    """A real tool-owner repo (marker committed) plus a linked worktree of it."""
    main = tmp_path / "Refinery"
    main.mkdir()
    _git("init", "-q", "-b", "main", cwd=main)
    (main / ".claude").mkdir()
    (main / ".claude" / "tool-owner").write_text("Uncle J's Refinery\n")
    (main / "tool.py").write_text("x = 1\n")
    _git("add", ".", cwd=main)
    _git("commit", "-q", "-m", "init", cwd=main)
    wt = tmp_path / "Refinery-topic"
    _git("worktree", "add", "-q", str(wt), "-b", "topic", cwd=main)
    client = make_checkout(tmp_path / "write-well")
    return main, wt, client


def _decide(cwd, target, env):
    return g.decide({"cwd": str(cwd), "tool_input": {"file_path": str(target)}},
                    env["sock_dir"], env["proc"], env["me"])


def test_stray_git_dir_does_not_group_scratchpads(env):
    temp_root = env["tmp_path"]
    (temp_root / ".git").mkdir()
    own_scratchpad = temp_root / "session-a" / "scratchpad"
    other_scratchpad = temp_root / "session-b" / "scratchpad"
    for scratchpad in (own_scratchpad, other_scratchpad):
        scratchpad.mkdir(parents=True)
    make_proc_entry(env["proc"], 20, cwd=other_scratchpad)
    make_socket(env["sock_dir"], 20)

    reason = _decide(env["own_checkout"], own_scratchpad / "notes.md", env)
    assert reason is None, reason
    assert g.checkout_root(own_scratchpad) is None
    assert g.checkout_root(other_scratchpad) is None


def test_real_checkout_below_stray_git_dir_is_detected(tmp_path):
    (tmp_path / ".git").mkdir()
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    _git("init", "-q", cwd=checkout)

    assert g.checkout_root(checkout / "file.py") == checkout.resolve()


def test_system_temp_root_is_ignored_even_with_git_head(tmp_path, monkeypatch):
    make_checkout(tmp_path)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))

    assert g.checkout_root(tmp_path / "file.py") is None


def test_tool_owner_denies_outside_session_in_main_checkout_without_live_owner(env, owner_repo):
    main, _, client = owner_repo
    reason = _decide(client, main / "tool.py", env)   # no live session in the Refinery
    assert reason and "tool-owner" in reason and "worktree add" in reason
    assert "requests/inbox" in reason and "Uncle J's Refinery" in reason


def test_tool_owner_allows_outside_session_in_its_own_worktree(env, owner_repo):
    _, wt, client = owner_repo
    assert _decide(wt, wt / "tool.py", env) is None        # working from the worktree
    assert _decide(client, wt / "tool.py", env) is None    # cwd elsewhere, target the worktree


def test_tool_owner_allows_owner_sessions(env, owner_repo):
    main, wt, _ = owner_repo
    assert _decide(main, main / "tool.py", env) is None    # the owner in its checkout
    assert _decide(wt, main / "tool.py", env) is None      # same repo via a worktree


def test_tool_owner_inbox_is_writable_but_not_escapable(env, owner_repo):
    main, _, client = owner_repo
    (main / "requests" / "inbox").mkdir(parents=True)
    assert _decide(client, main / "requests/inbox/2026-11-29-ww-lora.md", env) is None
    assert _decide(client, main / "requests/inbox/../../tool.py", env) is not None


def test_tool_owner_override_and_unmarked_repos(env, owner_repo):
    main, _, client = owner_repo
    plain = main.parent / "plain"
    plain.mkdir()
    _git("init", "-q", cwd=plain)
    assert _decide(client, plain / "f.py", env) is None    # no marker → old rule only
    (main / ".claude" / "allow-cross-session-edits").touch()
    assert _decide(client, main / "tool.py", env) is None


def test_git_common_dir_links_worktree_to_its_repo(owner_repo):
    main, wt, client = owner_repo
    assert g.git_common_dir(wt) == g.git_common_dir(main) == (main / ".git").resolve()
    assert g.git_common_dir(client) != g.git_common_dir(main)
    assert g.git_common_dir(None) is None


def test_inbox_notice_lists_open_requests(owner_repo):
    main, _, client = owner_repo
    assert g.inbox_notice(main) == ""
    inbox = main / "requests" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / "README.md").write_text("x")
    assert g.inbox_notice(main) == ""
    (inbox / "2026-11-29-write-well-lora.md").write_text("need LoRAs")
    note = g.inbox_notice(main)
    assert "1 open" in note and "2026-11-29-write-well-lora.md" in note
    assert g.inbox_notice(client) == ""


def test_refinery_is_marked_tool_owner():
    """The live rule depends on this committed marker; removing it switches the rule off."""
    root = Path(__file__).resolve().parent.parent
    assert (root / ".claude" / "tool-owner").read_text().strip() == "Uncle J's Refinery"
