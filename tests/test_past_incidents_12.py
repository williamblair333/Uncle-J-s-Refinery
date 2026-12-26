"""Regression tests for past incidents, round 12. Each was seen to fail with its fix undone (2026-12-25)."""
import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _skills_step(repo, home):
    text = (REPO / "healthcheck.sh").read_text(encoding="utf-8")
    step = re.search(r"^check_every_skill_installed\(\) {\n.*?^}\n", text, re.S | re.M).group(0)
    stubs = "".join(f'{h}() {{ echo "{h.upper()}: $*"; }}\n' for h in ("step", "ok", "bad", "hint", "record_fail"))
    done = subprocess.run(["bash", "-uc", f'REPO_ROOT="{repo}"\n{stubs}{step}check_every_skill_installed\n'],
                          capture_output=True, text=True, timeout=15, env={**os.environ, "HOME": str(home)})
    assert done.returncode == 0 and not done.stderr, done.stderr
    return done.stdout


# HANDOFF: "Current state (2026-05-26) — refinery-doctor implemented, PR #13 open"
# Cause: a pull brought new skills, nobody ran install-reliability.sh, and sessions answered "Unknown skill".
def test_healthcheck_names_a_skill_that_is_not_installed(tmp_path):
    skills, home = tmp_path / "repo/global-skills", tmp_path / "home"
    installed = home / ".claude/skills"
    installed.mkdir(parents=True)
    for n in range(8):
        (skills / f"skill-{n}").mkdir(parents=True)
        (skills / f"skill-{n}" / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    (skills / "notes").mkdir()  # no SKILL.md: not a skill

    out = _skills_step(tmp_path / "repo", home)
    assert "BAD: 8 of 8 skills not installed: skill-0 skill-1 skill-2 skill-3 skill-4 ...\n" in out

    for n in range(7):
        (installed / f"skill-{n}").symlink_to(skills / f"skill-{n}")
    (installed / "skill-7").symlink_to(tmp_path / "moved-away")
    out = _skills_step(tmp_path / "repo", home)
    assert "BAD: 1 of 8 skills not installed: skill-7\n" in out
    assert "install-reliability.sh" in out and "RECORD_FAIL: skills-not-installed" in out

    (installed / "skill-7").unlink()
    (installed / "skill-7").symlink_to(skills / "skill-7")
    assert "OK: all 8 skills installed" in _skills_step(tmp_path / "repo", home)


def test_healthcheck_runs_the_skills_step():
    text = (REPO / "healthcheck.sh").read_text(encoding="utf-8")
    assert re.search(r"^\s*check_every_skill_installed$", text, re.M)
