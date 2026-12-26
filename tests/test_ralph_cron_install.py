"""features/ralph-cron/install.sh: it must end when nobody can answer, and still ask again when somebody can."""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def install(tmp_path):
    """The installer in a copy of its own, with a fake crontab, claude and curl: no real job, no real message."""
    repo, bin_dir = tmp_path / "repo", tmp_path / "bin"
    for name in ("features/ralph-cron/install.sh", "scripts/ralph-cron-run.sh"):
        (repo / name).parent.mkdir(parents=True)
        shutil.copy(ROOT / name, repo / name)
    shutil.copytree(ROOT / "lib", repo / "lib")
    bin_dir.mkdir()
    table = tmp_path / "crontab.txt"
    (bin_dir / "crontab").write_text(
        f"#!/bin/bash\nif [ \"$1\" = -l ]; then cat '{table}' 2>/dev/null; else cat > '{table}.new' && mv '{table}.new' '{table}'; fi\n")
    for name in ("claude", "curl"):
        (bin_dir / name).write_text("#!/bin/bash\nexit 0\n")
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    (tmp_path / "plan.md").write_text("# plan\n")

    def run(answers="", **env):
        done = subprocess.run(["bash", str(repo / "features/ralph-cron/install.sh")], input=answers, text=True,
                              capture_output=True, timeout=30,
                              env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), **env})
        return done, table.read_text() if table.exists() else ""

    return run


@pytest.mark.parametrize("env", [{}, {"RALPH_PRD": "/nonexistent/plan.md"}])
def test_without_a_terminal_and_a_plan_it_stops_and_says_what_to_set(install, env):
    done, crontab = install(NON_INTERACTIVE="1", **env)
    assert done.returncode == 1 and "set RALPH_PRD" in done.stderr
    assert crontab == ""


def test_without_a_terminal_it_takes_the_plan_from_the_environment_and_a_second_run_changes_nothing(install, tmp_path):
    env = {"NON_INTERACTIVE": "1", "RALPH_PRD": str(tmp_path / "plan.md")}
    done, first = install(**env)
    assert done.returncode == 0, done.stderr
    assert first.count("uncle-j-ralph-plan") == 1 and f"RALPH_PRD='{tmp_path}/plan.md'" in first
    assert install(**env)[1] == first


def test_with_somebody_to_answer_a_wrong_path_is_asked_again(install, tmp_path):
    done, crontab = install(f"/nonexistent/plan.md\n{tmp_path}/plan.md\n\n\n\n")
    assert done.returncode == 0, done.stderr
    assert "File not found: /nonexistent/plan.md" in done.stderr
    assert "uncle-j-ralph-plan" in crontab
