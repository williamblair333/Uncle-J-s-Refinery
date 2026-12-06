"""docs/SKILLS.md matches what scripts/gen-skills-reference.py builds from the repo (STANDARDS docs-match-code).

Until 2026-12-06 the --check only ran as a health warning, and SKILLS.md drifted for a week (3 skills missing,
4 descriptions out of date). As a test, a skill edit can't merge with it stale. Fix: run scripts/gen-skills-reference.py
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_purpose_does_not_stop_at_an_abbreviation():
    import importlib.util
    spec = importlib.util.spec_from_file_location("gen_skills", REPO / "scripts" / "gen-skills-reference.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    text = gen.purpose("Add an upstream GPU tool (e.g. a trainer like ai-toolkit) to the stack. Second sentence.")
    assert text == "Add an upstream GPU tool (e.g. a trainer like ai-toolkit) to the stack."
    assert gen.purpose("Compare tools, i.e. pick one. More.").startswith("Compare tools, i.e. pick one.")


def test_skills_md_is_current():
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "gen-skills-reference.py"), "--check"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout + r.stderr).strip() + "\nRegenerate: python3 scripts/gen-skills-reference.py"
