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


@pytest.mark.parametrize("command", [
    "cd {} && gh pr create",
    "cd '{}' && git push && gh pr create",
    "cd {}; gh pr create",
    "cd {}\ngh pr create",
    "cd {} && gh pr create --title 'Follow a leading cd'",
    "cd {} && ls /opt/ci-cd && gh pr create",
])
def test_the_folder_the_command_goes_to_is_the_one_checked(project, tmp_path, command):
    """Until 2027-01-02 the session's folder was checked, whatever repo the PR was for."""
    r = run(tmp_path, command.format(project))
    assert r.returncode == 2, r.stderr
    assert "no gate report found" in r.stderr
    r = run(project, command.format(tmp_path))
    assert r.returncode == 0
    assert "not a git repo" in r.stderr


@pytest.mark.parametrize("command", [
    "cd {} && cd - && gh pr create",
    "cd {} && ls; popd; gh pr create",
    "(cd {} && ls); gh pr create",
    "git push; cd {}/missing && gh pr create",
    "cd {}/missing && gh pr create",
    "cd $D && gh pr create",
    "cd {} && if true; then cd /; fi; gh pr create",
    "cd {} && { pushd / ; } && gh pr create",
    "cd {} && ls;cd; gh pr create",
])
def test_any_other_change_of_folder_leaves_the_sessions_folder_checked(project, tmp_path, command):
    r = run(project, command.replace("{}", str(tmp_path)))
    assert r.returncode == 2, r.stderr


def test_cd_minus_is_not_read_as_a_folder(project, tmp_path, monkeypatch):
    monkeypatch.setenv("OLDPWD", str(tmp_path))
    assert run(project, "cd - && gh pr create").returncode == 2


def test_a_folder_under_home_is_found(project, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(project.parent))
    assert run(tmp_path, f"cd ~/{project.name} && gh pr create").returncode == 2
