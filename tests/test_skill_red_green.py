"""scripts/skill_red_green.py: deterministic grading of stored red/green skill runs."""
import json
import re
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


def untested(skills: Path, cases: list[dict], results: Path) -> list[str]:
    """Skills the model can start by itself that have no case with both runs stored."""
    tested = {c["skill"] for c in cases if all((results / f"{c['id']}.{run}.txt").is_file() for run in ("red", "green"))}
    startable = {skill.parent.name for skill in skills.glob("*/SKILL.md")
                 if not re.search(r"^disable-model-invocation:\s*true\s*$", skill.read_text(encoding="utf-8").split("---")[1],
                                  re.MULTILINE)}
    return sorted(startable - tested)


def test_every_skill_the_model_can_start_has_a_recorded_run():
    """A new skill needs a case in cases.json and both runs, or `disable-model-invocation: true`."""
    assert untested(ROOT / "global-skills", CASES["cases"], srg.BENCH / "results") == []


def test_a_skill_without_both_runs_is_named(tmp_path):
    for name, extra in (("new", ""), ("half", ""), ("done", ""), ("off", "disable-model-invocation: true\n")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(f"---\nname: {name}\n{extra}---\nbody\n")
    for run in ("h.red", "d.red", "d.green"):
        (tmp_path / f"{run}.txt").write_text("x")
    cases = [{"id": "h", "skill": "half"}, {"id": "d", "skill": "done"}]
    assert untested(tmp_path, cases, tmp_path) == ["half", "new"]


def test_prompt_mode_prefixes_green_only(capsys):
    srg.main(["--prompt", "jdi-now-what", "green"])
    green = capsys.readouterr().out
    srg.main(["--prompt", "jdi-now-what", "red"])
    red = capsys.readouterr().out
    assert green.startswith("Read SKILL.md") and not red.startswith("Read SKILL.md")
