"""Local-only integration tests for the bill-to-agent handoff."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/agit_handoff.py"
BRANCH = "Feature/Big-Change"
URL = "https://bill:private-value@example.invalid/Owner/Repo.git"


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Tester")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Tester")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.invalid")
    mail = tmp_path / "mail"
    mail.mkdir()
    stub = tmp_path / "qfmail"
    stub.write_text("""#!/bin/sh
set -eu
test "$1" = send
echo "$2" > ../slug
cp "$3" ../letter
echo 'sent request'
""")
    stub.chmod(0o700)
    monkeypatch.setenv("QF_AGIT_MAILDIR", str(mail))
    monkeypatch.setenv("QF_AGIT_QFMAIL", str(stub))
    git("init", "-b", "main", "upstream")
    monkeypatch.chdir(tmp_path / "upstream")
    Path("tracked").write_text("base\n")
    git("add", "tracked")
    git("commit", "-m", "base")
    git("clone", ".", "../work")
    monkeypatch.chdir(tmp_path / "work")
    git("switch", "-c", BRANCH)
    Path("tracked").write_text("change\n")
    git("commit", "-am", "change")
    return tmp_path


def run(*args, title="A change", ok=True, stdin=None):
    result = subprocess.run([sys.executable, SCRIPT, "--title", title, *args],
                            text=True, capture_output=True, stdin=stdin)
    assert "private-value" not in result.stdout + result.stderr
    assert result.returncode == (0 if ok else 1), result.stderr
    return result


def test_diff_excludes_upstream_changes(repo):
    (repo / "upstream" / "other").write_text("upstream only\n")
    git("-C", "../upstream", "add", "other")
    git("-C", "../upstream", "commit", "-m", "advance main")
    result = run("--repo", "Owner/Repo", "--dry-run")
    assert git("-C", "../upstream", "rev-parse", "HEAD") in result.stdout
    assert "Diff: 1 file changed" in result.stdout


def test_git_is_noninteractive(repo, monkeypatch):
    stub = repo / "git"
    stub.write_text("""#!/bin/sh
echo "$GIT_TERMINAL_PROMPT $GIT_ALLOW_PROTOCOL $(readlink /proc/self/fd/0)" >> "$LOG"
exec "$REAL_GIT" "$@"
""")
    stub.chmod(0o700)
    log = repo / "calls"
    monkeypatch.setenv("LOG", str(log))
    monkeypatch.setenv("REAL_GIT", shutil.which("git"))
    monkeypatch.setenv("PATH", f"{repo}:{os.environ['PATH']}")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "1")
    run("--repo", "Owner/Repo", "--dry-run", stdin=subprocess.PIPE)
    assert set(log.read_text().splitlines()) == {"0 file /dev/null"}


def test_handoff(repo):
    Path("body").write_text("Detailed description")
    result = run("--repo", "Owner/Repo", "--body-file", "body", "--note", "Review",
                 "--from", "Bill")
    bundle, = (repo / "mail").iterdir()
    assert re.fullmatch(r"Repo-feature-big-change-\d{8}T\d{6}\.bundle", bundle.name)
    assert bundle.stat().st_mode & 0o777 == 0o660
    assert (repo / "slug").read_text().strip() == "feature-big-change"
    head = git("rev-parse", "HEAD")
    assert result.stdout.splitlines() == [str(bundle), head, "sent request"]
    letter = (repo / "letter").read_text()
    for field in (str(bundle), hashlib.sha256(bundle.read_bytes()).hexdigest(), head,
                  git("rev-parse", "origin/main"), BRANCH, "Owner/Repo", "Commits: 1",
                  "1 file changed", "A change", "Bill", "Review"):
        assert field in letter
    assert letter.endswith("Detailed description")
    git("clone", "../upstream", "../fresh")
    git("-C", "../fresh", "fetch", str(bundle), f"refs/heads/{BRANCH}")
    assert git("-C", "../fresh", "rev-parse", "FETCH_HEAD") == head


@pytest.mark.parametrize("case,reason", [
    ("main", "main"), ("master", "master"), ("base", "base branch"),
    ("behind", "no commits"), ("dirty", "tracked"), ("staged", "tracked"),
    ("detached", "detached"), ("", "title"), ("bad\n", "title"), ("a\rb", "title"),
    ("mail", "mail directory"), ("qfmail", "qfmail"), ("large", "64 KiB"),
])
def test_refusal(repo, case, reason):
    args = ["--repo", "Owner/Repo"]
    if case in ("main", "master"):
        args.extend(["--branch", case])
    elif case == "base":
        git("update-ref", f"refs/remotes/origin/{BRANCH}", "origin/main")
        args.extend(["--base", f"origin/{BRANCH}"])
    elif case == "behind":
        git("branch", "old", "main")
        args.extend(["--branch", "old"])
    elif case in ("dirty", "staged"):
        Path("tracked").write_text("dirty")
        if case == "staged":
            git("add", "tracked")
    elif case == "detached":
        git("switch", "--detach")
    elif case == "mail":
        (repo / "mail").rmdir()
    elif case == "qfmail":
        (repo / "qfmail").unlink()
    elif case == "large":
        Path("large").write_text("é" * 32768)
        args.extend(["--body-file", "large"])
    err = run(*args, title=case, ok=False).stderr
    assert reason in err and len(err.splitlines()) == 1
    assert not list((repo / "mail").glob("*"))
    assert not (repo / "letter").exists()


@pytest.mark.parametrize("url", [URL, "git@example.invalid:Owner/Repo",
                                 "ssh://git@example.invalid:2222/Owner/Repo.git"])
def test_stale_dry_run(repo, url):
    git("remote", "set-url", "origin", url)
    git("switch", "--detach")
    result = run("--dry-run", "--branch", BRANCH)
    assert "base may be stale" in result.stderr
    assert "Owner/Repo" in result.stdout
    assert f"a bill session in {Path.cwd()}" in result.stdout
    assert not list((repo / "mail").iterdir())
    assert not (repo / "letter").exists()


def test_topic_defaults_to_the_branch_slug_and_can_be_set(repo):
    out = run("--repo", "Owner/Repo", "--dry-run").stdout.splitlines()
    assert out[0] == "Please open one AGit PR on Owner/Repo."
    assert "Topic: feature-big-change" in out
    assert "Topic: q168-topic" in run("--repo", "Owner/Repo", "--dry-run", "--topic", "q168-topic").stdout.splitlines()


@pytest.mark.parametrize("topic", ["", "Upper", "two words", "-o", "a\nHead: x", "a/b"])
def test_bad_topic_is_refused(repo, topic):
    assert "topic must" in run("--repo", "Owner/Repo", f"--topic={topic}", ok=False).stderr
    assert not list((repo / "mail").iterdir()) and not (repo / "letter").exists()


@pytest.mark.parametrize("number", ["871", "#871"])
def test_update_names_the_pr_and_never_asks_for_a_new_one(repo, number):
    run("--repo", "Owner/Repo", "--update", number, "--topic", "q168-topic")
    letter = (repo / "letter").read_text()
    assert letter.startswith("Please update AGit PR #871 on Owner/Repo. Don't open a new one.\n")
    assert "Please open" not in letter
    assert "Topic: q168-topic" in letter.splitlines()
    assert "Verify the bundle and read the diff first." in letter


@pytest.mark.parametrize("number", ["0", "-1", "x", "", "8 71", "#"])
def test_bad_pr_number_is_refused(repo, number):
    r = subprocess.run([sys.executable, SCRIPT, "--title", "T", "--repo", "Owner/Repo", f"--update={number}"],
                       text=True, capture_output=True)
    assert r.returncode == 2 and "expected a PR number" in r.stderr
    assert not list((repo / "mail").iterdir()) and not (repo / "letter").exists()


def test_fetch_updates_base(repo):
    git("-C", "../upstream", "commit", "--allow-empty", "-m", "advance main")
    updated = git("-C", "../upstream", "rev-parse", "HEAD")
    assert updated != git("rev-parse", "origin/main")
    result = run("--repo", "Owner/Repo", "--dry-run")
    assert f"Base: origin/main {updated}" in result.stdout
    assert not result.stderr


def test_send_failure(repo):
    (repo / "qfmail").write_text("#!/bin/sh\nexit 3\n")
    assert "send failed" in run("--repo", "Owner/Repo", ok=False).stderr
    assert not list((repo / "mail").iterdir())


def test_publish_collision(repo):
    import runpy
    publish = runpy.run_path(str(SCRIPT))["publish"]
    dest = repo / "mail" / "existing.bundle"
    dest.write_bytes(b"original")
    with pytest.raises(ValueError, match="publish"):
        publish(Path("tracked"), dest)
    assert dest.read_bytes() == b"original"
    assert list(dest.parent.iterdir()) == [dest]


@pytest.fixture
def installer_change(repo):
    """The repo has an installer test on main, and the branch changes the installer."""
    git("switch", "main")
    Path("scripts").mkdir()
    Path("scripts/clean-install-gate.sh").write_text("#!/bin/sh\n")
    git("add", "scripts")
    git("commit", "-m", "gate")
    git("push", "origin", "HEAD:refs/heads/with-gate")
    git("fetch", "origin")
    git("switch", BRANCH)
    git("rebase", "main")
    Path("install.sh").write_text("#!/bin/sh\n")
    git("add", "install.sh")
    git("commit", "-m", "installer")
    return ["--repo", "Owner/Repo", "--base", "origin/with-gate"]


def record_pass(commit):
    Path("state").mkdir(exist_ok=True)
    Path("state/clean-install-gate.json").write_text(f'{{"state": "pass", "git_head": "{commit}"}}')


def test_installer_change_without_a_clean_install_is_refused(repo, installer_change):
    err = run(*installer_change, ok=False).stderr
    assert "install.sh" in err and "bash scripts/clean-install-gate.sh" in err and len(err.splitlines()) == 1
    record_pass(git("rev-parse", "HEAD~1"))
    assert "clean-machine gate" in run(*installer_change, ok=False).stderr
    assert not list((repo / "mail").glob("*")) and not (repo / "letter").exists()


def test_installer_change_with_a_pass_for_its_head_goes_out(repo, installer_change):
    record_pass(git("rev-parse", "HEAD"))
    run(*installer_change)
    assert (repo / "letter").exists()


def test_the_check_also_runs_from_a_subfolder(repo, installer_change, monkeypatch):
    Path("docs").mkdir()
    monkeypatch.chdir("docs")
    assert "clean-machine gate" in run(*installer_change, ok=False).stderr
    assert not (repo / "letter").exists()


def test_a_branch_cannot_remove_the_installer_test_to_get_by(repo, installer_change):
    git("rm", "-q", "scripts/clean-install-gate.sh")
    git("commit", "-m", "no gate")
    Path(".first-run-gate").mkdir()
    Path(".first-run-gate/report.json").write_text(f'{{"state": "pass", "git_head": "{git("rev-parse", "HEAD")}"}}')
    assert "bash scripts/clean-install-gate.sh" in run(*installer_change, ok=False).stderr


def test_an_override_is_written_into_the_pr_body(repo, installer_change, monkeypatch):
    monkeypatch.setenv("GITEA_PR_GATE_OVERRIDE", "1")
    run(*installer_change)
    assert "no clean-machine gate pass" in (repo / "letter").read_text()


def test_a_repo_without_an_installer_test_is_not_asked_for_one(repo):
    Path("install.sh").write_text("#!/bin/sh\n")
    git("add", "install.sh")
    git("commit", "-m", "installer")
    run("--repo", "Owner/Repo")
    assert (repo / "letter").exists()
