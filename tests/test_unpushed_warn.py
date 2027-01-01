"""unpushed-warn: one warning per session and commit, and it still speaks when it can't remember."""

import json
import os
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "discipline" / "unpushed-warn.sh"


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "-c", "core.hooksPath=/dev/null", *args], check=True, capture_output=True)


def commit(repo):
    git(repo, "commit", "-q", "--allow-empty", "-m", "x")


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "up.git")], check=True)
    r = tmp_path / "r"
    subprocess.run(["git", "init", "-q", "-b", "main", str(r)], check=True)
    commit(r)
    git(r, "remote", "add", "origin", str(tmp_path / "up.git"))
    git(r, "push", "-q", "-u", "origin", "main")
    return r


def stop(repo, session="s1", stdin=None, **env):
    r = subprocess.run(["bash", str(HOOK)], cwd=repo, text=True, capture_output=True, timeout=30,
                       input=json.dumps({"session_id": session}) if stdin is None else stdin,
                       env={**os.environ, "UNPUSHED_WARN": "", **env})
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["systemMessage"] if r.stdout else ""


def test_silent_when_everything_is_pushed(repo):
    assert stop(repo) == ""


def test_once_per_session_and_commit(repo):
    commit(repo)
    assert "1 unpushed commit(s) on main" in stop(repo)
    assert stop(repo) == ""
    commit(repo)
    assert "2 unpushed" in stop(repo)
    assert stop(repo) == ""
    assert "2 unpushed" in stop(repo, session="s2")


def test_a_linked_worktree_has_its_own_memory(repo, tmp_path):
    commit(repo)
    git(repo, "worktree", "add", "-q", "--track", "-b", "b", str(tmp_path / "w"), "origin/main")
    commit(tmp_path / "w")
    assert stop(repo) and stop(tmp_path / "w")
    assert stop(repo) == "" and stop(tmp_path / "w") == ""
    assert subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True).stdout == b""


@pytest.mark.parametrize("stdin", ["", "not json", "{}"])
def test_warns_every_time_without_a_session_id(repo, stdin):
    commit(repo)
    assert stop(repo, stdin=stdin) and stop(repo, stdin=stdin)


def test_warns_when_it_cannot_remember(repo):
    commit(repo)
    (repo / ".git" / "unpushed-warn").mkdir()
    assert stop(repo) and stop(repo)


def test_an_open_stdin_does_not_hang_the_stop(repo):
    commit(repo)
    p = subprocess.Popen(["bash", str(HOOK)], cwd=repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "UNPUSHED_WARN": ""})
    try:
        assert p.wait(timeout=10) == 0
        assert "1 unpushed" in p.stdout.read()
    finally:
        p.kill()
        p.stdin.close()
        p.stdout.close()


def test_switch(repo):
    commit(repo)
    assert stop(repo, UNPUSHED_WARN="off") == ""
