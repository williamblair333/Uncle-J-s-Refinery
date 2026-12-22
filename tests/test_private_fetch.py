"""private_fetch.sh against real git, with a stand-in docker that runs git-upload-pack on a local folder."""
import os
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/private_fetch.sh"


def git(cwd, *args):
    done = subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.org",
                           "-c", "core.hooksPath=/dev/null", *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def box(tmp_path):
    server = tmp_path / "repos/bill/demo.git"
    server.parent.mkdir(parents=True)
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    git(work, "commit", "-q", "--allow-empty", "-m", "one")
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(server)], check=True)
    checkout = tmp_path / "checkout"
    subprocess.run(["git", "clone", "-q", str(server), str(checkout)], check=True)
    git(checkout, "remote", "set-url", "origin", "https://gitea.example.org/Bill/Demo.git")
    git(work, "commit", "-q", "--allow-empty", "-m", "two")
    git(work, "push", "-q", str(server), "main")
    fake = tmp_path / "bin/docker"
    fake.parent.mkdir()
    # docker exec -i -u USER CONTAINER git-upload-pack PATH
    fake.write_text(f'#!/bin/bash\necho "$*" >> "{tmp_path}/docker.log"\n'
                    '[ "$5" = gitea ] || { echo "No such container: $5" >&2; exit 1; }\nshift 5\nexec "$@"\n')
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}", "PRIVATE_FETCH_ROOT": str(tmp_path / "repos")}

    def run(*args, **extra):
        return subprocess.run(["bash", str(SCRIPT), *map(str, args)], capture_output=True, text=True,
                              env={**env, **extra}, cwd=checkout)

    run.checkout, run.head, run.log = checkout, git(work, "rev-parse", "HEAD"), tmp_path / "docker.log"
    return run


def test_updates_only_the_tracking_branch(box):
    before = git(box.checkout, "rev-parse", "HEAD")
    done = box()
    assert done.returncode == 0, done.stderr
    assert git(box.checkout, "rev-parse", "origin/main") == box.head
    assert git(box.checkout, "rev-parse", "HEAD") == before
    assert "1 commit(s) behind" in done.stdout and "merge --ff-only origin/main" in done.stdout
    assert "git-upload-pack" in box.log.read_text() and "receive-pack" not in box.log.read_text()


def test_says_nothing_about_being_behind_when_current(box):
    box()
    git(box.checkout, "merge", "-q", "--ff-only", "origin/main")
    done = box(box.checkout, "main")
    assert done.returncode == 0 and "behind" not in done.stdout


def test_missing_container_or_branch_fails(box):
    for args, extra in (((), {"PRIVATE_FETCH_CONTAINER": "elsewhere"}), ((box.checkout, "nope"), {})):
        done = box(*args, **extra)
        assert done.returncode == 1 and "failed" in done.stderr


@pytest.mark.parametrize("url", ["https://gitea.example.org/bill/a b", "https://gitea.example.org/bill/%Sx",
                                 "https://gitea.example.org/bill/$(id)", "https://gitea.example.org/../.."])
def test_odd_origin_urls_never_reach_docker(box, url):
    git(box.checkout, "remote", "set-url", "origin", url)
    done = box()
    assert done.returncode == 1 and "owner/repo" in done.stderr
    assert not box.log.exists()


def test_odd_settings_never_reach_docker(box):
    done = box(PRIVATE_FETCH_CONTAINER="gitea sh -c id")
    assert done.returncode == 1 and "unusable setting" in done.stderr
    assert not box.log.exists()
