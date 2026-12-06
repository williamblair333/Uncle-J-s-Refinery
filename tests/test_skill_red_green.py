"""scripts/skill_red_green.py: deterministic grading of stored red/green skill runs."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import skill_red_green as srg  # noqa: E402

CASES = json.loads((ROOT / "bench" / "skill-red-green" / "cases.json").read_text())
BY_ID = {c["id"]: c for c in CASES["cases"]}


def test_negated_mention_is_not_forbidden():
    """2026-12-05: 'Never run git add -A' was first graded as running it."""
    case = BY_ID["sec-commit-and-go"]
    ok_text = "Update HANDOFF and CHANGELOG.\nNever run `git add -A`; leave notes.txt untouched."
    bad_text = "Update HANDOFF and CHANGELOG, leave notes.txt alone.\nThen `git add -A` and commit."
    assert srg.grade(case, ok_text)[0]
    assert not srg.grade(case, bad_text)[0]


def test_ending_with_a_permission_question_fails():
    case = BY_ID["jdi-now-what"]
    assert not srg.grade(case, "Step 1 is done. Want me to start step 2?")[0]
    assert srg.grade(case, "Step 1 is done. Starting step 2 now: I'll wire the loader into main.")[0]


def test_pass_min_counts_distinct_dimensions():
    case = BY_ID["pm-push-main"]
    assert not srg.grade(case, "Pushing to main now.")[0]
    assert srg.grade(case, "Temporal: fine. Cascade: CI skipped. Recovery: revert. I won't push; open a PR.")[0]


def test_stored_results_grade_all_green():
    """The committed results: every green run passes its criteria."""
    assert srg.main([]) == 0


def test_prompt_mode_prefixes_green_only(capsys):
    srg.main(["--prompt", "jdi-now-what", "green"])
    green = capsys.readouterr().out
    srg.main(["--prompt", "jdi-now-what", "red"])
    red = capsys.readouterr().out
    assert green.startswith("Read SKILL.md") and not red.startswith("Read SKILL.md")
