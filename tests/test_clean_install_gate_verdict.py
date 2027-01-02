"""The clean-install gate passes only when the container finished its checks. A fake docker plays the container."""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

REPO = Path(__file__).resolve().parents[1]
RESULT = "echo 'INSTALL_RC=0 INSTALL_SECONDS=5' > \"$gate\"/result"


def _gate(tmp_path, container, *args, **extra_env):
    root = tmp_path / "root"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(REPO / "scripts/clean-install-gate.sh", root / "scripts")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(f"""#!/usr/bin/env bash
[ "$1" = run ] || exit 0
for a in "$@"; do case "$a" in *:/gate) gate="${{a%:/gate}}" ;; esac; done
{container}
""")
    docker.chmod(0o755)
    git = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path), "GATE_CACHE": str(tmp_path / "cache"), **git, **extra_env}
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *command], cwd=root, env=env, check=True)
    (root / "state").mkdir()
    (root / "state/clean-install-gate.json").write_text(json.dumps({"state": "pass", "git_head": "an older commit"}))
    return subprocess.run(["bash", str(root / "scripts/clean-install-gate.sh"), *args], env=env, capture_output=True,
                          text=True, timeout=60)


@pytest.mark.parametrize(("container", "said"), [
    (f"{RESULT}; exit 137", "exited 137 before the checks finished"),
    (f"{RESULT}; exit 0", "before the checks finished"),
    (f"{RESULT}; echo > \"$gate\"/fails; exit 1", "exited 1 before the checks finished"),
    ("exit 1", "before install.sh finished"),
    (f"{RESULT}; echo 'no skills' > \"$gate\"/fails", "1 check(s)"),
])
def test_an_unfinished_or_failed_run_does_not_pass(tmp_path, container, said):
    res = _gate(tmp_path, container)
    assert res.returncode == 1, res.stdout + res.stderr
    assert "GATE: fail" in res.stdout
    assert said in res.stdout
    assert not (tmp_path / "root/state/clean-install-gate.json").exists(), "the old pass must not outlive a failed run"


def test_it_runs_at_low_priority_inside_the_container_too(tmp_path):
    """On 2027-01-02 two of these made a spoken alert time out. Each half of the script says at what priority it runs."""
    res = _gate(tmp_path, "nice >&2; exit 1")
    assert "before install.sh finished" in res.stdout
    log = (tmp_path / "root/state/clean-install-gate.log").read_text()
    assert int(log.split()[-1]) >= 10, log
    bin_dir = tmp_path / "bin"
    (bin_dir / "apt-get").write_text("#!/bin/sh\nnice\nexit 1\n")   # the first thing --inside starts; it ends there
    (bin_dir / "apt-get").chmod(0o755)
    script = (REPO / "scripts/clean-install-gate.sh").read_text().replace("-qq >/dev/null", "-qq", 1)
    res = subprocess.run(["bash", "-c", script, "gate", "--inside"], capture_output=True, text=True, timeout=60,
                         env={"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path)})
    assert int(res.stdout.split()[0]) >= 10, res.stdout + res.stderr


def test_a_finished_run_without_failures_passes(tmp_path):
    res = _gate(tmp_path, f"{RESULT}; echo > \"$gate\"/fails")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "GATE: pass" in res.stdout
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path / "root", text=True).strip()
    report = json.loads((tmp_path / "root/state/clean-install-gate.json").read_text())
    assert report == {"state": "pass", "git_head": head}


@pytest.mark.parametrize(("args", "env"), [(["--worktree"], {}), ([], {"GATE_SHIM_PLUGIN_FAIL": "1"})])
def test_a_run_that_did_not_test_the_commit_records_no_pass_for_it(tmp_path, args, env):
    res = _gate(tmp_path, f"{RESULT}; echo > \"$gate\"/fails", *args, **env)
    assert res.returncode == 0, res.stdout + res.stderr
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path / "root", text=True).strip()
    report = tmp_path / "root/state/clean-install-gate.json"
    assert not report.exists() or json.loads(report.read_text())["git_head"] != head


HERE = {"CLEAN_GATE_THROWAWAY": "1", "CI": "true"}


def _here(tmp_path, changed, base="HEAD~1", moved_from=None, **env):
    """`--here BASE` after a commit that adds `changed`, or moves `moved_from` there. A fake mkdir refuses /gate, so no test can ever start the
    installer: "blocked, /gate exists" means that the gate had decided to run."""
    root = tmp_path / "root"
    (root / "scripts").mkdir(parents=True)
    for name in ("clean-install-gate.sh", "gitea_pr.py"):
        shutil.copy(REPO / "scripts" / name, root / "scripts")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "mkdir"
    fake.write_text(f'#!/usr/bin/env bash\n[ "$1" = /gate ] && exit 1\nexec {shutil.which("mkdir")} "$@"\n')
    fake.chmod(0o755)
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path), "GATE_DOCKERENV": str(fake), **env}

    def git(*args):
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=t", "-c",
                        "user.email=t@example.invalid", *args], cwd=root, env=env, check=True, capture_output=True)

    git("init", "-q")
    if moved_from:
        (root / moved_from).parent.mkdir(parents=True)
        (root / moved_from).write_text("echo one\necho two\necho three\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    (root / changed).parent.mkdir(parents=True, exist_ok=True)
    if moved_from:
        git("mv", moved_from, changed)
    else:
        with (root / changed).open("a") as f:
            f.write("# changed\n")
    git("add", "-A")
    git("commit", "-qm", "change")
    return subprocess.run(["bash", str(root / "scripts/clean-install-gate.sh"), "--here", *([base] if base else [])],
                          env=env, capture_output=True, text=True, timeout=60)


def test_here_skips_a_change_that_cannot_break_the_install(tmp_path):
    res = _here(tmp_path, "docs/x.md", **HERE)
    assert (res.returncode, "GATE: skipped" in res.stdout) == (0, True), res.stdout + res.stderr


@pytest.mark.parametrize(("changed", "base"), [
    ("install.sh", "HEAD~1"), ("hooks/x/y.sh", "HEAD~1"), ("scripts/clean-install-gate.sh", "HEAD~1"),
    ("docs/x.md", "no-such-commit"), ("docs/x.md", None),
])
def test_here_runs_for_an_install_change_and_when_it_cannot_tell(tmp_path, changed, base):
    res = _here(tmp_path, changed, base, **HERE)
    assert (res.returncode, "/gate exists" in res.stdout) == (2, True), res.stdout + res.stderr


def test_here_runs_when_a_hook_is_moved_away(tmp_path):
    res = _here(tmp_path, "docs/a.sh", moved_from="hooks/a.sh", **HERE)
    assert (res.returncode, "/gate exists" in res.stdout) == (2, True), res.stdout + res.stderr


@pytest.mark.parametrize("missing", ["CLEAN_GATE_THROWAWAY", "CI", "GATE_DOCKERENV"])
def test_here_refuses_outside_a_throwaway_container(tmp_path, missing):
    res = _here(tmp_path, "install.sh", **{**HERE, missing: "/nonexistent"})
    assert (res.returncode, "--here needs" in res.stdout) == (2, True), res.stdout + res.stderr
