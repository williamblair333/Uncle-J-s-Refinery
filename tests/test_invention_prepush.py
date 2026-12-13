import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts/invention_prepush_install.py"
MIRRORS = ".quality/mirrors.txt"
SOURCE = "figures/a/SOURCE.md"
INVENTION = "inventions/x.txt"
MARKER = "private-marker-874"


def git(repo, *args, check=True):
    return subprocess.run(["git", "-C", repo, *args], check=check,
                          capture_output=True, text=True)


def manage(action, *repos, status):
    result = subprocess.run([sys.executable, INSTALLER, action, *repos],
                            capture_output=True, text=True)
    assert result.stdout.splitlines() == [f"{repo}: {status}" for repo in repos]
    assert result.returncode == int(status != ("missing" if action == "uninstall" else "installed"))


def commit(repo, path, data):
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    if data is None:
        file.unlink()
    else:
        file.write_text(data)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "update")


@pytest.fixture
def clone(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    git(tmp_path, "init", "--bare", "-b", "main", "remote")
    git(tmp_path, "clone", "remote", "local")
    repo = tmp_path / "local"
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    return repo


@pytest.fixture
def repo(clone):
    manage("install", clone, status="installed")
    commit(clone, "readme", "initial")
    git(clone, "push", "origin", "main")
    return clone


def refused(repo, path):
    remote = repo.parent / "remote"
    before = git(remote, "rev-parse", "main").stdout
    push = git(repo, "push", "origin", "main", check=False)
    assert push.returncode
    assert git(remote, "rev-parse", "main").stdout == before
    assert path in push.stderr and "refs/heads/main" in push.stderr
    assert MARKER not in push.stderr


@pytest.mark.parametrize("path,line", [
    (INVENTION, ""), (SOURCE, "invention: yes"), (SOURCE, "  Invention:\t YES   "),
    (SOURCE, "INVENTION:yes"), ("SOURCE.md", "invention: yes"),
])
def test_refuse(repo, path, line):
    commit(repo, MIRRORS, " # ignored\nmirror")
    commit(repo, path, f"{MARKER}\n{line}\n")
    (repo / MIRRORS).unlink()
    refused(repo, path)


@pytest.mark.parametrize("config", [None, "", "  \n# comment\n  # another"])
def test_unmirrored(repo, config):
    if config is not None:
        commit(repo, MIRRORS, config)
    for path in (INVENTION, SOURCE):
        commit(repo, path, "invention: yes")
        git(repo, "push", "origin", "main")


@pytest.mark.parametrize("path", [INVENTION, SOURCE])
def test_branch_cannot_empty_the_mirror_list(repo, path):
    """main lists a mirror; a branch that deletes or empties mirrors.txt is still checked against main's list."""
    commit(repo, MIRRORS, "mirror")
    git(repo, "push", "origin", "main")
    for emptied in (None, "# no mirrors\n"):
        git(repo, "checkout", "-q", "-B", "sneak", "main")
        commit(repo, MIRRORS, emptied)
        commit(repo, path, f"{MARKER}\ninvention: yes\n")
        push = git(repo, "push", "origin", "sneak", check=False)
        assert push.returncode and path in push.stderr and MARKER not in push.stderr
        assert git(repo.parent / "remote", "rev-parse", "--verify", "--quiet", "sneak", check=False).returncode


def test_ordinary(repo):
    commit(repo, MIRRORS, "mirror")
    commit(repo, SOURCE, "invention: no")
    git(repo, "push", "origin", "main")


@pytest.mark.parametrize("path", [INVENTION, SOURCE])
def test_existing_tip(repo, path):
    commit(repo, MIRRORS, "")
    commit(repo, path, "invention: yes")
    git(repo, "push", "origin", "main")
    commit(repo, MIRRORS, "mirror")
    commit(repo, "ordinary", "safe")
    refused(repo, path)


def test_merge(repo):
    commit(repo, MIRRORS, "mirror")
    git(repo, "switch", "-c", "side")
    commit(repo, INVENTION, MARKER)
    git(repo, "switch", "main")
    git(repo, "merge", "--no-ff", "-m", "merge", "side")
    refused(repo, INVENTION)


@pytest.mark.parametrize("path", [INVENTION, SOURCE])
def test_transient_change(repo, path):
    commit(repo, MIRRORS, "mirror")
    commit(repo, path, "invention: yes")
    commit(repo, path, None)
    refused(repo, path)


def test_delete_branch(repo):
    git(repo, "push", "origin", "HEAD:refs/heads/old")
    commit(repo, MIRRORS, "mirror")
    commit(repo, INVENTION, MARKER)
    git(repo, "push", "origin", "--delete", "old")


def test_shared_hook(clone):
    commit(clone, "readme", "initial")
    other = clone.parent / "other"
    git(clone, "worktree", "add", other)
    for repo in (clone, other):
        manage("check", repo, status="missing")
        manage("install", repo, status="installed")
        manage("check", clone, other, status="installed")
        manage("uninstall", repo, status="missing")
        manage("check", clone, other, status="missing")


@pytest.mark.parametrize("kind", ["foreign", "dangling", "hookspath"])
def test_blocked(clone, kind):
    hook = clone / ".git/hooks/pre-push"
    if kind == "hookspath":
        git(clone, "config", "core.hooksPath", "elsewhere")
    elif kind == "foreign":
        hook.write_text("keep")
    else:
        hook.symlink_to("elsewhere")
    for action in ("install", "check", "uninstall"):
        manage(action, clone, status="hookspath" if kind == "hookspath" else "blocked")
    if kind == "foreign":
        assert hook.read_text() == "keep"
    elif kind == "dangling":
        assert hook.readlink() == Path("elsewhere")
    else:
        assert not hook.is_symlink() and not hook.exists()


def test_new_branch_root(clone):
    manage("install", clone, status="installed")
    commit(clone, INVENTION, MARKER)
    commit(clone, INVENTION, None)
    commit(clone, MIRRORS, "mirror")
    push = git(clone, "push", "origin", "main", check=False)
    assert push.returncode and INVENTION in push.stderr
    assert not git(clone.parent / "remote", "show-ref", check=False).stdout


def test_unreadable_source(repo):
    commit(repo, MIRRORS, "mirror")
    (repo / "SOURCE.md").write_bytes(b"\xff")
    commit(repo, "readme", "changed")
    push = git(repo, "push", "origin", "main", check=False)
    assert push.returncode
    assert "invention-prepush: error, push refused" in push.stderr.splitlines()
