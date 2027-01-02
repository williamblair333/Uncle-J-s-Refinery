"""features/product-quality/hooks/pr-gate-guard.sh: which commands it takes for opening a PR.

Each test runs the real hook in a small git repo that has a brief, a runtime change and no gate report, so a
command the hook recognises is refused (exit 2) and one it doesn't see passes silently.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "features" / "product-quality" / "hooks" / "pr-gate-guard.sh"


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    repo = tmp_path_factory.mktemp("project")

    def git(*args):
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "core.hooksPath=/dev/null", *args], check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    (repo / "PRODUCT.md").write_text("brief\n")
    git("add", ".")
    git("commit", "-qm", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "tool.py").write_text("print(1)\n")
    git("add", ".")
    git("commit", "-qm", "change")
    return repo


def run(project, command):
    env = {k: v for k, v in os.environ.items() if k != "PRODUCT_GATE_OVERRIDE"}
    return subprocess.run(["bash", str(HOOK)], input=json.dumps({"tool_input": {"command": command}}),
                          cwd=project, env=env, capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("command", [
    "gh pr create --title x",
    "git push && gh pr create",
    "GH_TOKEN=x gh pr create --title x",
    "cd /x && A=1 B='two words' gh pr create",
    'GH_REPO="a b" gh pr create',
    "env GH_TOKEN=x gh pr create",
    "PRODUCT_GATE_OVERRIDE=0 gh pr create",
    "PRODUCT_GATE_OVERRIDE=1 true; gh pr create",
    "PRODUCT_GATE_OVERRIDE=1 gh pr create && gh pr create",
])
def test_opening_a_pr_without_a_report_is_refused(project, command):
    r = run(project, command)
    assert r.returncode == 2, r.stderr
    assert "no gate report found" in r.stderr


@pytest.mark.parametrize("command", [
    'echo "gh pr create"',
    "# GH_TOKEN=x then gh pr create",
    "gh pr list",
    "X=1 gh pr view 3",
    "git log --grep='A=1 gh pr create'",
])
def test_a_mention_or_another_command_passes(project, command):
    r = run(project, command)
    assert (r.returncode, r.stderr) == (0, "")


@pytest.mark.parametrize("command", [
    "PRODUCT_GATE_OVERRIDE=1 gh pr create",
    "cd /x && GH_TOKEN=x PRODUCT_GATE_OVERRIDE=1 gh pr create --title x",
])
def test_the_override_in_the_command_is_honoured_and_said(project, command):
    r = run(project, command)
    assert r.returncode == 0
    assert "override in effect" in r.stderr
