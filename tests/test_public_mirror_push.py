"""scripts/public_mirror_push.sh: only main and tags reach the public mirror, fast-forward only (QF q87)."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/public_mirror_push.sh"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name):
    (repo / name).write_text(name)
    git(repo, "add", name)
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", name)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def setup(tmp_path):
    gitea = tmp_path / "gitea.git"
    github = tmp_path / "github.git"
    for bare in (gitea, github):
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    work = tmp_path / "work"   # where merges land (stands in for Gitea's main)
    subprocess.run(["git", "clone", "-q", str(gitea), str(work)], check=True, capture_output=True)
    commit(work, "a")
    git(work, "push", "-q", "origin", "HEAD:main")
    host = tmp_path / "host"   # the host checkout the script runs in
    subprocess.run(["git", "clone", "-q", str(gitea), str(host)], check=True, capture_output=True)
    git(host, "remote", "add", "github", str(github))
    (host / "scripts").mkdir()
    shutil.copy(SCRIPT, host / "scripts")
    alerts = tmp_path / "alerts"
    alert = tmp_path / "alert.sh"
    alert.write_text(f'printf "%s\\n" "$1" >> {alerts}\n')
    env = {**os.environ, "PUBLIC_MIRROR_ROOT": str(host), "PUBLIC_MIRROR_ALERT": f"bash {alert}",
           "PUBLIC_MIRROR_URL": str(github), "PUBLIC_MIRROR_CRED_HELPER": "", "PUBLIC_MIRROR_AUTH_CMD": "true"}

    def run(*args, **extra):
        return subprocess.run(["bash", str(host / "scripts/public_mirror_push.sh"), *args],
                              env={**env, **extra}, capture_output=True, text=True, timeout=60)

    def heads():
        return sorted(line.split("\t")[1] for line in
                      git(github, "for-each-ref", "--format=%(objectname)\t%(refname)").splitlines())
    return type("S", (), dict(gitea=gitea, github=github, work=work, host=host, run=run, heads=heads, env=env,
                              alerts=alerts, log=host / "state/public-mirror.log"))


def test_pushes_main_and_tags_only(setup):
    git(setup.work, "tag", "v1")
    git(setup.work, "push", "-q", "origin", "v1")
    git(setup.work, "checkout", "-qb", "qf/secret-branch")
    commit(setup.work, "b")
    git(setup.work, "push", "-q", "origin", "qf/secret-branch")
    result = setup.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert setup.heads() == ["refs/heads/main", "refs/tags/v1"]
    assert git(setup.github, "rev-parse", "main") == git(setup.gitea, "rev-parse", "main")


def test_a_tag_outside_main_or_only_here_stays_private(setup):
    git(setup.work, "checkout", "-qb", "qf/secret-branch")
    secret = commit(setup.work, "b")
    git(setup.work, "tag", "on-the-branch")
    git(setup.work, "push", "-q", "origin", "on-the-branch")
    git(setup.host, "tag", "only-here")
    checked = setup.run("--check")
    assert "not pushed, their commits aren't in main: on-the-branch" in checked.stdout, checked.stdout + checked.stderr
    result = setup.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert setup.heads() == ["refs/heads/main"]
    assert subprocess.run(["git", "-C", str(setup.github), "cat-file", "-e", secret], capture_output=True).returncode != 0


def test_the_time_limit_is_told(setup):
    bin_dir = setup.host.parent / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text(f'#!/bin/sh\ncase "$*" in *"ls-remote --heads"*) sleep 2 ;; esac\nexec {shutil.which("git")} "$@"\n')
    (bin_dir / "git").chmod(0o755)
    result = subprocess.run(["timeout", "1", "bash", str(setup.host / "scripts/public_mirror_push.sh")],
                            env={**setup.env, "PATH": f"{bin_dir}:{os.environ['PATH']}"}, capture_output=True, text=True, timeout=60)
    assert result.returncode == 124
    assert "stopped by its time limit" in setup.alerts.read_text()
    assert setup.heads() == []


def test_fast_forward_and_idempotent(setup):
    assert setup.run().returncode == 0
    git(setup.work, "checkout", "-q", "main")
    new = commit(setup.work, "c")
    git(setup.work, "push", "-q", "origin", "main")
    assert setup.run().returncode == 0
    assert git(setup.github, "rev-parse", "main") == new
    again = setup.run()
    assert again.returncode == 0 and "main up to date" in setup.log.read_text()


def test_diverged_github_main_is_refused_and_alerted(setup):
    assert setup.run().returncode == 0
    other = setup.host.parent / "other"
    subprocess.run(["git", "clone", "-q", str(setup.github), str(other)], check=True, capture_output=True)
    rogue = commit(other, "rogue")
    git(other, "push", "-q", "origin", "HEAD:main")
    git(setup.work, "checkout", "-q", "main")
    commit(setup.work, "d")
    git(setup.work, "push", "-q", "origin", "main")
    result = setup.run()
    assert result.returncode == 1
    assert git(setup.github, "rev-parse", "main") == rogue  # untouched: no force
    assert "REFUSED" in setup.log.read_text() and "REFUSED" in setup.alerts.read_text()


def test_check_pushes_nothing(setup):
    result = setup.run("--check")
    assert result.returncode == 0 and "would push main" in result.stdout
    assert setup.heads() == []


def test_off_switch(setup):
    (setup.host / "state").mkdir()
    (setup.host / "state/disabled-features").write_text("public-mirror-push\n")
    result = setup.run()
    assert result.returncode == 0 and "switched off" in result.stdout
    assert setup.heads() == []


def test_unreachable_github_fails_and_alerts(setup):
    result = setup.run(PUBLIC_MIRROR_URL=str(setup.host.parent / "missing.git"))
    assert result.returncode == 1 and "can't reach" in setup.alerts.read_text()


def test_check_proves_push_rights(setup):
    result = setup.run("--check", PUBLIC_MIRROR_AUTH_CMD="false")
    assert result.returncode == 1 and "push rights: NO" in result.stdout
    assert setup.heads() == []
    ok = setup.run("--check")
    assert ok.returncode == 0 and "push rights: yes" in ok.stdout


def test_url_comes_from_config(setup):
    (setup.host / "config").mkdir()
    (setup.host / "config/qf-public-mirrors.txt").write_text(f"# public\n{setup.github}\n")
    env_url = {k: v for k, v in os.environ.items()}
    result = subprocess.run(["bash", str(setup.host / "scripts/public_mirror_push.sh")],
                            env={**env_url, "PUBLIC_MIRROR_ROOT": str(setup.host),
                                 "PUBLIC_MIRROR_CRED_HELPER": "", "PUBLIC_MIRROR_ALERT": "true"},
                            capture_output=True, text=True, timeout=60)
    # The config holds host/owner/repo; the script turns it into https://<address>.git, which a
    # local path isn't, so the push fails: proof the configured address (not a remote) was used.
    assert result.returncode == 1 and "FAIL ls-remote https://" in setup.log.read_text()


def test_credentials_are_per_command_only():
    import re
    code = "\n".join(line for line in SCRIPT.read_text().splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"\bgit_?\b[^\n]*\bconfig\b", code) and "set-url" not in code
    text = code
    assert "credential.helper=" in text and "gh auth git-credential" in text


def test_check_never_alerts(setup):
    assert setup.run("--check", PUBLIC_MIRROR_URL=str(setup.host.parent / "missing.git")).returncode == 1
    assert not setup.alerts.exists()


def test_bad_usage(setup):
    assert setup.run("--force").returncode == 2


def test_print_cron_line(setup):
    out = setup.run("--print-cron").stdout
    assert "scripts/public_mirror_push.sh" in out and out.rstrip().endswith("# qf-public-mirror-push")
    assert "timeout 300" in out


def test_post_merge_hook_runs_it_in_the_background():
    hook = (ROOT / "scripts/post-merge-hook.sh").read_text()
    assert "scripts/public_mirror_push.sh" in hook and "timeout" in hook
