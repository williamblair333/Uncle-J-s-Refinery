"""q70: a real git pre-push hook runs the push tests for pushes no Claude hook sees.

A push from inside a script (ship.sh, a just recipe) never reaches the PreToolUse
gate, so 12-06 #587 went out with a failing test. scripts/git_prepush_tests.py is
installed as .git/hooks/pre-push and runs scripts/preflight_push_tests.py for the
pushed commit. Real git, a real bare remote, a real push.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / "scripts" / "git_prepush_tests.py"
PREFLIGHT = REPO / "scripts" / "preflight_push_tests.py"


def git(root, *args, check=True):
    return subprocess.run(["git", *args], cwd=root, check=check, capture_output=True, text=True,
                          timeout=120)


@pytest.fixture
def work(tmp_path, monkeypatch):
    for name in ("PREFLIGHT_PUSH_BASE", "PREFLIGHT_PUSH_BUDGET", "PREFLIGHT_COMMAND"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    root = tmp_path / "work"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "widget.py").write_text("VALUE = 1\n")
    (root / "tests").mkdir()
    (root / "tests" / "test_widget.py").write_text(
        "import widget\n\ndef test_value():\n    assert widget.VALUE == 1, 'widget broke'\n")
    (root / "tests" / "conftest.py").write_text(
        "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent.parent))\n")
    (root / "scripts").mkdir()
    shutil.copyfile(PREFLIGHT, root / "scripts" / PREFLIGHT.name)
    shutil.copyfile(HOOK, root / "scripts" / HOOK.name)
    os.chmod(root / "scripts" / HOOK.name, 0o755)   # committed executable, as in the repo
    (root / ".gitignore").write_text(".venv\n")
    # pytest for the hook's interpreter, as in tests/test_preflight_push_tests.py
    (root / ".venv").symlink_to(sys.prefix, target_is_directory=True)
    git(root, "add", ".")
    git(root, "commit", "-qm", "initial")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(root, "remote", "add", "origin", str(remote))
    git(root, "push", "-q", "origin", "main")
    git(root, "fetch", "-q", "origin")
    hook = root / ".git" / "hooks" / "pre-push"
    hook.symlink_to(root / "scripts" / HOOK.name)
    git(root, "switch", "-qc", "topic")
    return root


def break_widget(root):
    (root / "widget.py").write_text("VALUE = 2\n")
    git(root, "commit", "-qam", "break widget")


def test_script_push_with_failing_test_is_refused(work):
    break_widget(work)
    push = git(work, "push", "origin", "topic", check=False)
    assert push.returncode != 0, push.stdout + push.stderr
    assert "widget broke" in push.stderr
    assert git(work, "ls-remote", "origin", "refs/heads/topic").stdout == ""


def test_script_push_with_passing_tests_goes_through(work):
    (work / "widget.py").write_text("VALUE = 1\n# comment\n")
    git(work, "commit", "-qam", "harmless")
    push = git(work, "push", "origin", "topic", check=False)
    assert push.returncode == 0, push.stdout + push.stderr
    assert git(work, "ls-remote", "origin", "refs/heads/topic").stdout


def test_a_recorded_pass_is_not_run_twice(work):
    """The Claude gate already ran the tests for this commit: the git hook must not run them again."""
    (work / "widget.py").write_text("VALUE = 1\n# comment\n")
    git(work, "commit", "-qam", "harmless")
    first = subprocess.run([sys.executable, str(work / "scripts" / PREFLIGHT.name)], cwd=work,
                           capture_output=True, text=True, timeout=120)
    assert first.returncode == 0, first.stdout + first.stderr
    push = git(work, "push", "origin", "topic", check=False)
    assert push.returncode == 0, push.stdout + push.stderr
    assert "already passed" in push.stderr


def test_pushing_a_commit_other_than_head_is_refused(work):
    break_widget(work)
    git(work, "branch", "broken")
    git(work, "switch", "-q", "main")
    push = git(work, "push", "origin", "broken", check=False)
    assert push.returncode != 0
    assert "not the checked-out HEAD" in push.stderr


def test_commits_already_on_the_remote_need_no_tests(work):
    git(work, "switch", "-q", "main")
    git(work, "tag", "v1")
    break_widget(work)   # HEAD now differs from the tagged commit, and its tests fail
    push = git(work, "push", "origin", "v1", check=False)
    assert push.returncode == 0, push.stdout + push.stderr


def test_hook_is_committed_executable():
    """git skips a hook that isn't executable (with only a hint), so the mode must be in the tree."""
    mode = subprocess.run(["git", "ls-files", "-s", "scripts/git_prepush_tests.py"], cwd=REPO,
                          capture_output=True, text=True, check=True).stdout.split()[0]
    assert mode == "100755"


def test_branch_deletion_is_allowed(work):
    git(work, "push", "-q", "--no-verify", "origin", "main:refs/heads/old")
    break_widget(work)
    push = git(work, "push", "origin", "--delete", "old", check=False)
    assert push.returncode == 0, push.stdout + push.stderr


def test_origin_main_commit_pushed_to_a_url_needs_no_tests(work, tmp_path):
    """q91: public_mirror_push.sh pushes origin/main to a bare URL; that commit passed review and CI."""
    break_widget(work)   # failing tests, so a test run would refuse
    git(work, "push", "-q", "--no-verify", "origin", "topic:main")
    git(work, "fetch", "-q", "origin")
    git(work, "switch", "-qc", "other", "HEAD~1")   # HEAD differs from origin/main too
    mirror = tmp_path / "mirror.git"
    git(tmp_path, "init", "-q", "--bare", str(mirror))
    push = git(work, "push", str(mirror), "refs/remotes/origin/main:refs/heads/main", check=False)
    assert push.returncode == 0, push.stdout + push.stderr
    assert "widget broke" not in push.stderr


def test_new_commit_pushed_to_a_url_still_runs_tests(work, tmp_path):
    break_widget(work)
    mirror = tmp_path / "mirror.git"
    git(tmp_path, "init", "-q", "--bare", str(mirror))
    push = git(work, "push", str(mirror), "topic:refs/heads/topic", check=False)
    assert push.returncode != 0 and "widget broke" in push.stderr
