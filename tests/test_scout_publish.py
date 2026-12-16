"""scout publish: agent's clone keeps one branch, scout-auto, and pushes it as one AGit PR.

The origin here is a plain bare repo: it stores refs/for/main as an ordinary ref and ignores push
options, so these tests can't show Gitea updating an existing AGit PR with -o force-push=true. That
still needs a check on qf-canary before scout runs this for real.
"""
import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("scout_publish", REPO / "scripts" / "scout" / "publish.py")
pub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pub)


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def repos(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.invalid")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    git(origin, "config", "receive.advertisePushOptions", "true")
    # Gitea's AGit is meant to apply -o force-push=true to a rebased branch (not yet proven, see the
    # module docstring); a plain bare repo ignores push options, so the test forces the refspec instead.
    # Production keeps the plain AGit refspec.
    monkeypatch.setattr(pub, "AGIT_REFSPEC", "+" + pub.AGIT_REFSPEC)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(origin), str(seed)], check=True, capture_output=True)
    (seed / "scout" / "finds").mkdir(parents=True)
    (seed / "scout" / "answers.json").write_text("{}\n")
    (seed / "README.md").write_text("x\n")
    (seed / ".gitignore").write_text("state/\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(seed, "push", "-q", "origin", "HEAD:main")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
    return origin, seed, clone


def main_advances(seed, name="README.md"):
    (seed / name).write_text((seed / name).read_text() + "more\n")
    git(seed, "commit", "-qam", "main moves")
    git(seed, "push", "-q", "origin", "HEAD:main")


def scout_writes(clone, slug="a__b"):
    (clone / "scout" / "finds").mkdir(parents=True, exist_ok=True)
    (clone / "scout" / "finds" / f"{slug}.md").write_text(f"# {slug}\n")
    (clone / "scout" / "answers.json").write_text('{"%s": "yes"}\n' % slug)


def agit_ref(origin):
    r = subprocess.run(["git", "-C", str(origin), "rev-parse", "--verify", "-q", "refs/for/main"],
                       capture_output=True, text=True)
    return r.stdout.strip() or None


def test_prepare_creates_branch_at_origin_main(repos):
    origin, _, clone = repos
    pub.prepare(clone)
    assert git(clone, "branch", "--show-current") == pub.BRANCH
    assert git(clone, "rev-parse", "HEAD") == git(origin, "rev-parse", "main")


def test_publish_commits_allowed_paths_and_pushes_agit(repos):
    origin, _, clone = repos
    pub.prepare(clone)
    scout_writes(clone)
    assert pub.publish(clone, date="2026-12-16") == "pushed"
    head = git(clone, "rev-parse", "HEAD")
    assert agit_ref(origin) == head
    assert git(clone, "show", "--name-only", "--format=", "HEAD").split() == [
        "scout/answers.json", "scout/finds/a__b.md"]


def test_nothing_changed_pushes_nothing(repos):
    origin, _, clone = repos
    pub.prepare(clone)
    assert pub.publish(clone, date="2026-12-16") == "nothing"
    assert agit_ref(origin) is None


def test_other_dirty_path_refuses(repos):
    origin, _, clone = repos
    pub.prepare(clone)
    scout_writes(clone)
    (clone / "README.md").write_text("tampered\n")
    with pytest.raises(pub.PublishError, match="README.md"):
        pub.publish(clone, date="2026-12-16")
    assert agit_ref(origin) is None


@pytest.mark.parametrize("bad", ["scout/finds/../x.md", "scout/finds/a/b.md", "scout/map.md",
                                 "scout/handoffs/x.txt"])
def test_allowed_path_rule(bad):
    assert not pub.allowed(bad)


@pytest.mark.parametrize("good", ["scout/answers.json", "scout/finds/o__r.md", "scout/handoffs/o-1__r.x.md"])
def test_allowed_path_rule_accepts(good):
    assert pub.allowed(good)


def test_unmerged_branch_is_rebased_and_keeps_its_finds(repos):
    origin, seed, clone = repos
    pub.prepare(clone)
    scout_writes(clone, "a__b")
    pub.publish(clone, date="2026-12-16")
    main_advances(seed)
    pub.prepare(clone)
    assert (clone / "scout" / "finds" / "a__b.md").exists()
    main = git(origin, "rev-parse", "main")
    assert git(clone, "merge-base", "HEAD", main) == main
    scout_writes(clone, "c__d")
    assert pub.publish(clone, date="2026-12-17") == "pushed"
    files = git(clone, "diff", "--name-only", main, "HEAD").split()
    assert files == ["scout/answers.json", "scout/finds/a__b.md", "scout/finds/c__d.md"]
    assert agit_ref(origin) == git(clone, "rev-parse", "HEAD")


def test_merged_branch_resets_to_main(repos):
    origin, seed, clone = repos
    pub.prepare(clone)
    scout_writes(clone)
    pub.publish(clone, date="2026-12-16")
    # The PR merges: main now contains the branch tip.
    git(seed, "pull", "-q", "--ff-only", str(clone), pub.BRANCH)
    git(seed, "push", "-q", "origin", "HEAD:main")
    main_advances(seed)
    pub.prepare(clone)
    assert git(clone, "rev-parse", "HEAD") == git(origin, "rev-parse", "main")


def test_rebase_conflict_aborts_and_refuses(repos):
    origin, seed, clone = repos
    pub.prepare(clone)
    scout_writes(clone)
    pub.publish(clone, date="2026-12-16")
    (seed / "scout" / "answers.json").write_text('{"other": "no"}\n')
    git(seed, "commit", "-qam", "conflicting answers on main")
    git(seed, "push", "-q", "origin", "HEAD:main")
    with pytest.raises(pub.PublishError, match="rebase"):
        pub.prepare(clone)
    assert git(clone, "status", "--porcelain") == ""
    assert not (clone / ".git" / "rebase-merge").exists()


def test_prepare_refuses_a_dirty_clone(repos):
    _, _, clone = repos
    (clone / "README.md").write_text("local edit\n")
    with pytest.raises(pub.PublishError, match="dirty"):
        pub.prepare(clone)


def test_cycle_runs_scout_between(repos, monkeypatch):
    origin, _, clone = repos
    calls = []

    def fake_scout(root):
        calls.append(git(root, "branch", "--show-current"))
        scout_writes(root)
        return 0

    assert pub.cycle(clone, run_scout=fake_scout, date="2026-12-16") == 0
    assert calls == [pub.BRANCH]
    assert agit_ref(origin) == git(clone, "rev-parse", "HEAD")


def test_cycle_scout_failure_still_publishes_what_it_wrote(repos):
    origin, _, clone = repos

    def failing_scout(root):
        scout_writes(root)
        return 1

    assert pub.cycle(clone, run_scout=failing_scout, date="2026-12-16") == 1
    assert agit_ref(origin) == git(clone, "rev-parse", "HEAD")


def test_second_cycle_is_refused_while_one_runs(repos):
    import fcntl
    import os
    _, _, clone = repos
    fd = os.open(clone / ".git" / "scout-publish.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        ran = []
        assert pub.cycle(clone, run_scout=lambda r: ran.append(r) or 0, date="2026-12-16") == 1
        assert ran == []
    finally:
        os.close(fd)


def test_switched_off_cycle_touches_nothing(repos, monkeypatch):
    _, _, clone = repos
    monkeypatch.setattr(pub, "_disabled", lambda root: True)
    ran = []
    assert pub.cycle(clone, run_scout=lambda r: ran.append(r) or 0, date="2026-12-16") == 0
    assert ran == []
    assert git(clone, "branch", "--show-current") == "main"


def test_outgoing_commit_outside_the_allowlist_refuses(repos):
    # A commit on scout-auto that touches anything else (e.g. replayed after a main force-push) never ships.
    origin, _, clone = repos
    pub.prepare(clone)
    (clone / "README.md").write_text("sneaked in\n")
    git(clone, "commit", "-qam", "not scout's")
    scout_writes(clone)
    with pytest.raises(pub.PublishError, match="README.md"):
        pub.publish(clone, date="2026-12-16")
    assert agit_ref(origin) is None


@pytest.mark.parametrize("kind", ["symlink", "executable"])
def test_allowlisted_path_must_be_a_plain_file(repos, kind):
    origin, _, clone = repos
    pub.prepare(clone)
    find = clone / "scout" / "finds" / "a__b.md"
    find.parent.mkdir(parents=True, exist_ok=True)
    if kind == "symlink":
        find.symlink_to("../../README.md")
    else:
        find.write_text("# a__b\n")
        find.chmod(0o755)
    with pytest.raises(pub.PublishError, match="a__b.md"):
        pub.publish(clone, date="2026-12-16")
    assert agit_ref(origin) is None


def test_repo_hooks_never_run(repos, tmp_path):
    origin, _, clone = repos
    marker = tmp_path / "hook-ran"
    hooks = clone / ".githooks"
    hooks.mkdir()
    for name in ("pre-commit", "commit-msg", "post-commit", "pre-push", "post-checkout", "pre-rebase"):
        (hooks / name).write_text(f"#!/bin/sh\necho {name} >> {marker}\n")
        (hooks / name).chmod(0o755)
    git(clone, "config", "core.hooksPath", ".githooks")
    (clone / ".git" / "info" / "exclude").write_text(".githooks/\n")
    pub.prepare(clone)
    scout_writes(clone)
    assert pub.publish(clone, date="2026-12-16") == "pushed"
    assert not marker.exists()


def test_cycle_prepare_failure_skips_scout(repos):
    _, _, clone = repos
    (clone / "README.md").write_text("local edit\n")
    ran = []
    assert pub.cycle(clone, run_scout=lambda r: ran.append(r) or 0, date="2026-12-16") == 1
    assert ran == []
