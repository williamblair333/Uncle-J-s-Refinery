"""agent-runner-update.sh: fast-forward agent's runner, refuse anything else, and alert on every failure (QF f6)."""

import os
from pathlib import Path
import subprocess

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "agent-runner-update.sh"
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, text):
    (repo / name).write_text(text)
    git("add", name, cwd=repo)
    git("commit", "-qm", name, cwd=repo)
    return git("rev-parse", "HEAD", cwd=repo)


@pytest.fixture
def repos(tmp_path):
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git("init", "-q", "-b", "main", cwd=upstream)
    commit(upstream, "a.txt", "one\n")
    runner = tmp_path / "runner"
    git("clone", "-q", str(upstream), str(runner))
    git("checkout", "-q", "--detach", "origin/main", cwd=runner)
    alerts = tmp_path / "alerts"
    stub = tmp_path / "alert.sh"
    stub.write_text(f'#!/bin/bash\nprintf "%s\\n" "$1" >> {alerts}\n')
    stub.chmod(0o755)
    return upstream, runner, alerts, stub


def run(runner, stub):
    env = {**ENV, "RUNNER_UPDATE_ALERT": str(stub)}
    return subprocess.run(["bash", str(SCRIPT), str(runner)], env=env, capture_output=True, text=True, timeout=30)


def test_fast_forwards_to_origin_main(repos):
    upstream, runner, alerts, stub = repos
    new = commit(upstream, "b.txt", "two\n")
    result = run(runner, stub)
    assert result.returncode == 0, result.stderr
    assert git("rev-parse", "HEAD", cwd=runner) == new
    assert "runner-update ok" in result.stdout
    assert not alerts.exists()


def test_up_to_date_is_ok_and_quiet(repos):
    _, runner, alerts, stub = repos
    result = run(runner, stub)
    assert result.returncode == 0, result.stderr
    assert not alerts.exists()


def test_dirty_runner_is_refused_and_alerted(repos):
    upstream, runner, alerts, stub = repos
    old = git("rev-parse", "HEAD", cwd=runner)
    commit(upstream, "b.txt", "two\n")
    (runner / "a.txt").write_text("edited\n")
    result = run(runner, stub)
    assert result.returncode == 1
    assert "tracked files changed" in result.stderr
    assert git("rev-parse", "HEAD", cwd=runner) == old
    assert (runner / "a.txt").read_text() == "edited\n"
    assert alerts.read_text().count("agent runner not updated") == 1


def test_untracked_state_does_not_block(repos):
    upstream, runner, alerts, stub = repos
    (runner / "state").mkdir()
    (runner / "state" / "stack-alerts-pending.json").write_text("{}")
    new = commit(upstream, "b.txt", "two\n")
    assert run(runner, stub).returncode == 0
    assert git("rev-parse", "HEAD", cwd=runner) == new


def test_rewritten_main_is_not_a_fast_forward(repos):
    upstream, runner, alerts, stub = repos
    old = git("rev-parse", "HEAD", cwd=runner)
    git("checkout", "-q", "--orphan", "other", cwd=upstream)
    commit(upstream, "c.txt", "three\n")
    git("branch", "-qf", "main", "other", cwd=upstream)
    result = run(runner, stub)
    assert result.returncode == 1
    assert "not a fast-forward" in result.stderr
    assert git("rev-parse", "HEAD", cwd=runner) == old
    assert alerts.exists()


def test_unreachable_origin_alerts(repos, tmp_path):
    _, runner, alerts, stub = repos
    git("remote", "set-url", "origin", str(tmp_path / "gone"), cwd=runner)
    result = run(runner, stub)
    assert result.returncode == 1
    assert "fetch of origin main failed" in result.stderr
    assert alerts.exists()


def test_unreadable_status_is_refused_and_alerted(repos):
    upstream, runner, alerts, stub = repos
    old = git("rev-parse", "HEAD", cwd=runner)
    commit(upstream, "b.txt", "two\n")
    (runner / ".git" / "index").write_bytes(b"not an index")
    result = run(runner, stub)
    assert result.returncode == 1
    assert "cannot read git status" in result.stderr
    assert git("rev-parse", "HEAD", cwd=runner) == old
    assert alerts.exists()


def test_not_a_checkout(tmp_path, repos):
    _, _, alerts, stub = repos
    result = run(tmp_path / "nothing", stub)
    assert result.returncode == 1
    assert "not a checkout" in result.stderr
