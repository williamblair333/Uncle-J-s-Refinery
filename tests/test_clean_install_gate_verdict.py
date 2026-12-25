"""The clean-install gate passes only when the container finished its checks. A fake docker plays the container."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest

REPO = Path(__file__).resolve().parents[1]
RESULT = "echo 'INSTALL_RC=0 INSTALL_SECONDS=5' > \"$gate\"/result"


def _gate(tmp_path, container):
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
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path), "GATE_CACHE": str(tmp_path / "cache"), **git}
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=root, env=env, check=True)
    return subprocess.run(["bash", str(root / "scripts/clean-install-gate.sh")], env=env, capture_output=True,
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


def test_a_finished_run_without_failures_passes(tmp_path):
    res = _gate(tmp_path, f"{RESULT}; echo > \"$gate\"/fails")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "GATE: pass" in res.stdout
