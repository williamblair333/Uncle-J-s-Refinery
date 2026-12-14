"""Exercise the approved upgrade path with local command and notification stubs."""

import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


POLL = Path(__file__).resolve().parents[1] / "scripts" / "stack-alerts-poll.sh"
PROJECT = """[tool.uv.sources]
a = { git = "https://example.com/a" }
b = { git = "https://example.com/b" }
local = { path = "vendor/local" }
"""


@pytest.fixture
def poll(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    for directory in ("state", "lib", "scripts", "bin"):
        (root / directory).mkdir(parents=True)
    (root / "pyproject.toml").write_text(PROJECT)
    pending = root / "state" / "stack-alerts-pending.json"
    pending.write_text(json.dumps({"message_id": 42, "sent_at": "", "packages": ["a", "b"]}))
    (root / "state" / "reply").write_text("approved")
    (root / "lib" / "notify.sh").write_text(
        """notify_poll_reply() {
  local reply_file="$PROJ_ROOT/state/reply"
  if [[ -f "$reply_file" ]]; then
    cat "$reply_file"
    rm -- "$reply_file"
  else
    printf 'pending'
  fi
}
notify_send_text() {
  printf '%s\n' "$1" > "$PROJ_ROOT/state/notification"
}
"""
    )
    recorder = """
import json, os, sys
for fd in (8, 9):
    assert not os.path.exists(f"/proc/self/fd/{fd}"), fd
with open(os.environ["POLL_CALLS"], "a") as output:
    print(json.dumps([os.getcwd(), os.environ.get("UV_LOCK_HELD"), sys.argv[1:]]), file=output)
"""
    uv = root / "bin" / "uv"
    uv.write_text(
        "#!/usr/bin/env python3\n" + recorder
        # QF q93: a real `uv lock` rewrites uv.lock in the work dir; the restore tests need that write.
        + 'if os.environ.get("UV_TEST_WRITE_LOCK") and sys.argv[1] == "lock":\n'
        + '    open("uv.lock", "a").write("upgraded\\n")\n'
        + 'sys.exit(int(os.environ.get("UV_TEST_EXIT", "0")))\n'
    )
    uv.chmod(0o755)
    (root / "scripts" / "uv-lock-pr.py").write_text(
        recorder + 'print("OPENED example PR")\nprint("second line")\n'
    )
    claude = root / "bin" / "claude"
    claude.write_text('#!/bin/bash\ntouch "$POLL_CLAUDE_MARKER"\nexit 99\n')
    claude.chmod(0o755)
    # QF f6: sync needs a live stack (a .venv) owned by the running user. The fixture's checkout is one; a
    # test can pretend to be someone else with POLL_FAKE_USER.
    (root / ".venv").mkdir()
    fake_id = root / "bin" / "id"
    fake_id.write_text(
        '#!/bin/bash\n[ "$1" = -un ] && [ -n "$POLL_FAKE_USER" ] && { echo "$POLL_FAKE_USER"; exit 0; }\n'
        'exec /usr/bin/id "$@"\n'
    )
    fake_id.chmod(0o755)
    monkeypatch.delenv("POLL_FAKE_USER", raising=False)

    for name in (
        "UJ_STATE_DIR", "UJ_SECRETS_FILE", "STACK_ALERTS_WORK_DIR",
        "STACK_ALERTS_PR_MODE", "UV_LOCK_HELD", "CLAUDE_BIN", "UV_TEST_WRITE_LOCK",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("QF_STACK_ALERTS_POLL_ROOT", str(root))
    monkeypatch.setenv("POLL_CALLS", str(root / "calls"))
    monkeypatch.setenv("POLL_CLAUDE_MARKER", str(root / "claude-called"))
    monkeypatch.setenv("PATH", os.pathsep.join((str(root / "bin"), os.environ["PATH"])))

    def run():
        result = subprocess.run(["bash", str(POLL)], capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        assert not (root / "claude-called").exists()
        calls = root / "calls"
        notification = root / "state" / "notification"
        return (
            [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else [],
            notification.read_text().rstrip("\n"),
        )

    return root, pending, run


def test_default_lock_and_inexact_sync(poll):
    root, pending, run = poll
    calls, message = run()
    assert calls == [
        [str(root), None, [
            "lock", "--upgrade-package", "a", "--upgrade-package", "b", "--project", str(root)
        ]],
        [str(root), None, ["sync", "--inexact", "--project", str(root)]],
    ]
    assert message == f"🔧 Upgraded a b (uv lock + uv sync --inexact in {root})"
    assert not pending.exists()


def test_pr_mode_uses_work_dir_and_skips_sync(poll, tmp_path, monkeypatch):
    root, pending, run = poll
    work_dir = tmp_path / "other checkout"
    work_dir.mkdir()
    (work_dir / "pyproject.toml").write_text(PROJECT)
    monkeypatch.setenv("STACK_ALERTS_PR_MODE", "1")
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    calls, message = run()
    assert calls[0] == [
        str(work_dir), None, [
            "lock", "--upgrade-package", "a", "--upgrade-package", "b", "--project", str(work_dir)
        ],
    ]
    assert [call[1:] for call in calls[1:]] == [["1", ["--repo", str(work_dir), "open"]]]
    assert message == "🔧 Upgraded a b; OPENED example PR"
    assert (work_dir / "state" / "uv-lock.lock").is_file()
    assert not (root / "state" / "uv-lock.lock").exists()
    assert not pending.exists()


def test_telegram_escapes_checkout_path(poll, tmp_path, monkeypatch):
    _, _, run = poll
    work_dir = tmp_path / "<checkout & tools>"
    (work_dir / ".venv").mkdir(parents=True)  # a live stack: sync needs a venv the runner owns (QF f6)
    (work_dir / "pyproject.toml").write_text(PROJECT)
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    calls, message = run()
    assert [call[2][0] for call in calls] == ["lock", "sync"]
    assert "&lt;checkout &amp; tools&gt;" in message


@pytest.mark.parametrize("package", ["transitive", "local"])
def test_package_without_git_source_refuses_whole_upgrade(poll, package):
    _, pending, run = poll
    state = json.loads(pending.read_text())
    state["packages"] = ["a", package]
    pending.write_text(json.dumps(state))
    calls, message = run()
    assert calls == []
    assert message == f"Upgrade refused: packages without a git source in pyproject.toml: {package}"
    assert not pending.exists()


def test_missing_checkout_project_refuses_upgrade(poll, monkeypatch):
    root, pending, run = poll
    work_dir = root / "child"
    work_dir.mkdir()
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    calls, message = run()
    assert calls == []
    assert message == f"Upgrade refused: missing pyproject.toml in {work_dir}."
    assert not pending.exists()


def test_failed_approval_write_reports_failure_and_cleans_up(poll):
    root, pending, run = poll
    mv = root / "bin" / "mv"
    mv.write_text("#!/bin/bash\nexit 1\n")
    mv.chmod(0o755)
    original_state = pending.read_text()
    calls, message = run()
    assert calls == []
    assert message == "Upgrade failed: could not save the approval."
    assert pending.read_text() == original_state
    assert list(pending.parent.glob(f"{pending.name}.*")) == [
        pending.with_name(f"{pending.name}.lock"),
    ]


@pytest.mark.parametrize("bad_package", ["--extra", "b; false", "b\nc", "b\x00", None])
def test_invalid_package_refuses_whole_upgrade(poll, bad_package):
    _, pending, run = poll
    state = json.loads(pending.read_text())
    state["packages"] = ["a", bad_package]
    pending.write_text(json.dumps(state))
    calls, message = run()
    assert calls == []
    assert message == "Upgrade refused: invalid pending package list."
    assert not pending.exists()


@pytest.mark.parametrize("work_dir", ["relative", ""])
def test_invalid_work_dir_refuses_upgrade(poll, monkeypatch, work_dir):
    _, pending, run = poll
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", work_dir)
    calls, message = run()
    assert calls == []
    assert "must be an absolute existing directory" in message
    assert not pending.exists()


def test_busy_lock_retries_consumed_approval(poll, monkeypatch):
    root, pending, run = poll
    # Keep the production timeout in argv and shorten the actual wait for this test.
    flock = root / "bin" / "flock"
    monkeypatch.setenv("REAL_FLOCK", shutil.which("flock"))
    flock.write_text(
        """#!/bin/bash
if [[ "$*" == "-E 75 -w 600 9" ]]; then
  exec "$REAL_FLOCK" -E 75 -n 9
fi
exec "$REAL_FLOCK" "$@"
"""
    )
    flock.chmod(0o755)
    guard = root / "state" / "uv-lock.lock"
    with guard.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        calls, message = run()
        assert calls == []
        assert "busy" in message
        assert json.loads(pending.read_text())["approved"] is True
        assert not (root / "state" / "reply").exists()

    calls, message = run()
    assert [call[2][0] for call in calls] == ["lock", "sync"]
    assert message.startswith("🔧 Upgraded a b")
    assert not pending.exists()


def test_uv_lock_failure_reports_manual_command(poll, monkeypatch):
    root, pending, run = poll
    monkeypatch.setenv("UV_TEST_EXIT", "17")
    calls, message = run()
    assert len(calls) == 1
    assert message == (
        f"Upgrade failed (uv lock, exit 17) — run by hand: cd {root}"
        " &amp;&amp; uv lock --upgrade-package a --upgrade-package b --project ."
        " &amp;&amp; uv sync --inexact --project ."
    )
    assert not pending.exists()


REFUSED = "Upgrade refused: as {} only the PR path is allowed here (STACK_ALERTS_PR_MODE=1)."


def test_sync_needs_the_runner_to_own_the_live_stack(poll, monkeypatch):
    """QF f6: ownership decides, not a username, so other hosts and a successor's login keep syncing."""
    root, pending, run = poll
    monkeypatch.setenv("POLL_FAKE_USER", "someone-else")  # checkout + .venv belong to the real user
    calls, message = run()
    assert calls == []
    assert message == REFUSED.format("someone-else")


def test_override_names_the_only_sync_user(poll, monkeypatch):
    root, pending, run = poll
    me = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
    monkeypatch.setenv("STACK_ALERTS_SYNC_USER", "nobody-here")
    calls, message = run()
    assert calls == [] and message == REFUSED.format(me)
    (root / "state" / "reply").write_text("approved")
    pending.write_text(json.dumps({"message_id": 42, "sent_at": "", "packages": ["a", "b"]}))
    monkeypatch.setenv("STACK_ALERTS_SYNC_USER", me)
    calls, message = run()
    assert [call[2][0] for call in calls] == ["lock", "sync"]


@pytest.mark.parametrize("user", ["agent", "uj-notify"])
def test_job_clone_without_venv_takes_only_the_pr_path(poll, tmp_path, monkeypatch, user):
    """agent's own clone is agent-owned but has no venv: it isn't a live stack, so only the PR path runs."""
    root, pending, run = poll
    (root / ".venv").rmdir()
    calls, message = run()
    me = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
    assert calls == []
    assert message == REFUSED.format(me)

    monkeypatch.setenv("POLL_FAKE_USER", user)
    work_dir = tmp_path / "agent clone"
    work_dir.mkdir()
    (work_dir / "pyproject.toml").write_text(PROJECT)
    pending.write_text(json.dumps({"message_id": 42, "sent_at": "", "packages": ["a", "b"]}))
    (root / "state" / "reply").write_text("approved")
    monkeypatch.setenv("STACK_ALERTS_PR_MODE", "1")
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    calls, message = run()
    assert [call[2][0] for call in calls] == ["lock", "--repo"]
    assert message == "🔧 Upgraded a b; OPENED example PR"


def git_work_dir(path, upstream=None):
    """A committed checkout with a tracked uv.lock, like agent's job clone (QF q93)."""
    path.mkdir()
    (path / "pyproject.toml").write_text(PROJECT)
    (path / "uv.lock").write_text("locked\n")
    (path / ".gitignore").write_text("state/\n")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    for args in (
        ["init", "-q", "-b", "main"],
        ["-c", "user.name=t", "-c", "user.email=t@t", "add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"],
        ["remote", "add", "origin", "http://gitea.example/agent-bot/Uncle-J-s-Refinery.git"],
    ):
        subprocess.run(["git", "-C", str(path), *args], check=True, env=env)
    if upstream:
        subprocess.run(["git", "-C", str(path), "remote", "add", "upstream", upstream], check=True, env=env)
    return path


def git_status(path):
    return subprocess.run(
        ["git", "-C", str(path), "status", "--porcelain"], capture_output=True, text=True, check=True,
    ).stdout


@pytest.mark.parametrize("upstream, expected", [
    (None, []),
    ("http://gitea.example/bill/Uncle-J-s-Refinery.git", ["--upstream-repo", "bill/Uncle-J-s-Refinery"]),
])
def test_pr_mode_targets_the_upstream_remote_only_when_there_is_one(
    poll, tmp_path, monkeypatch, upstream, expected,
):
    """QF q93: a fork clone's uv.lock PR goes to its upstream; a checkout without one keeps origin."""
    _, _, run = poll
    work_dir = git_work_dir(tmp_path / "clone", upstream)
    monkeypatch.setenv("STACK_ALERTS_PR_MODE", "1")
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    calls, message = run()
    assert calls[1][2] == ["--repo", str(work_dir), *expected, "open"]
    assert message == "🔧 Upgraded a b; OPENED example PR"


@pytest.mark.parametrize("upstream", ["git@gitea.example:bill/Uncle-J-s-Refinery.git", "http://gitea.example/"])
def test_pr_mode_refuses_an_unreadable_upstream(poll, tmp_path, monkeypatch, upstream):
    _, pending, run = poll
    work_dir = git_work_dir(tmp_path / "clone", upstream)
    monkeypatch.setenv("STACK_ALERTS_PR_MODE", "1")
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    calls, message = run()
    assert calls == []
    assert message.startswith("Upgrade refused: the upstream remote")
    assert not pending.exists()


@pytest.mark.parametrize("pr_exit", [0, 1])
def test_pr_mode_restores_a_lock_that_was_clean(poll, tmp_path, monkeypatch, pr_exit):
    """QF q93: poll's own `uv lock` write is undone, PR or not, so 03:00 auto-maintain doesn't find a dirty clone."""
    root, _, run = poll
    if pr_exit:
        (root / "scripts" / "uv-lock-pr.py").write_text("import sys\nsys.exit(1)\n")
    work_dir = git_work_dir(tmp_path / "clone", "http://gitea.example/bill/Uncle-J-s-Refinery.git")
    monkeypatch.setenv("STACK_ALERTS_PR_MODE", "1")
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    monkeypatch.setenv("UV_TEST_WRITE_LOCK", "1")
    _, message = run()
    assert git_status(work_dir) == ""
    assert (work_dir / "uv.lock").read_text() == "locked\n"
    assert ("Upgrade failed (uv-lock-pr open" in message) == bool(pr_exit)


def test_pr_mode_keeps_a_lock_that_was_already_dirty(poll, tmp_path, monkeypatch):
    work_dir = git_work_dir(tmp_path / "clone", "http://gitea.example/bill/Uncle-J-s-Refinery.git")
    (work_dir / "uv.lock").write_text("someone's edit\n")
    _, _, run = poll
    monkeypatch.setenv("STACK_ALERTS_PR_MODE", "1")
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    monkeypatch.setenv("UV_TEST_WRITE_LOCK", "1")
    run()
    assert (work_dir / "uv.lock").read_text() == "someone's edit\nupgraded\n"


def test_pr_mode_keeps_a_staged_lock_change(poll, tmp_path, monkeypatch):
    """A staged uv.lock edit with the work tree back at HEAD is still someone's work (codex review, q93)."""
    work_dir = git_work_dir(tmp_path / "clone", "http://gitea.example/bill/Uncle-J-s-Refinery.git")
    (work_dir / "uv.lock").write_text("staged edit\n")
    subprocess.run(["git", "-C", str(work_dir), "add", "uv.lock"], check=True)
    (work_dir / "uv.lock").write_text("locked\n")
    _, _, run = poll
    monkeypatch.setenv("STACK_ALERTS_PR_MODE", "1")
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    run()
    staged = subprocess.run(["git", "-C", str(work_dir), "show", ":uv.lock"], capture_output=True, text=True).stdout
    assert staged == "staged edit\n"


def test_pr_mode_waits_on_a_held_maintain_lock_and_leaves_the_clone_alone(poll, tmp_path, monkeypatch):
    """auto-maintain holds <clone>/state/uv-lock.lock for its whole run; poll in PR mode must not touch the clone."""
    root, pending, run = poll
    work_dir = git_work_dir(tmp_path / "clone", "http://gitea.example/bill/Uncle-J-s-Refinery.git")
    (work_dir / "state").mkdir()
    flock = root / "bin" / "flock"
    monkeypatch.setenv("REAL_FLOCK", shutil.which("flock"))
    flock.write_text(
        '#!/bin/bash\n[[ "$*" == "-E 75 -w 600 9" ]] && exec "$REAL_FLOCK" -E 75 -n 9\nexec "$REAL_FLOCK" "$@"\n'
    )
    flock.chmod(0o755)
    monkeypatch.setenv("STACK_ALERTS_PR_MODE", "1")
    monkeypatch.setenv("STACK_ALERTS_WORK_DIR", str(work_dir))
    monkeypatch.setenv("UV_TEST_WRITE_LOCK", "1")
    head = subprocess.run(["git", "-C", str(work_dir), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
    with (work_dir / "state" / "uv-lock.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        calls, message = run()
    assert calls == []
    assert "busy" in message
    assert git_status(work_dir) == ""
    assert subprocess.run(["git", "-C", str(work_dir), "rev-parse", "HEAD"], capture_output=True, text=True).stdout == head
    assert json.loads(pending.read_text())["approved"] is True
