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
