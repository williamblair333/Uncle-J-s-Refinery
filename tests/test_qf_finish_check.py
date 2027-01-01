"""q123: scripts/qf_finish_check.py reads the QF finish plan and says what is late."""
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/qf_finish_check.py"

PLAN = """# QF finish plan: critical path (written 2026-12-16 by manager)

## Critical path
| day | William step (reviewed script, logged, voice call) | unblocks |
|---|---|---|
| 12-15 | AT4: old step DONE | AT4 |
| 12-16 | MC: approve merge credential | X3 |
| 12-17 | AT5: password content search | AT5 |
| 12-17 | X9: second step same day | X9 |
| 12-18 | X2: gateway move | X2 |
"""


def run(plan_path, today="2026-12-17", age_h=1.0, extra=()):
    if plan_path.exists():
        t = time.time() - age_h * 3600
        os.utime(plan_path, (t, t))
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--plan", str(plan_path), "--today", today, *extra],
        capture_output=True, text=True, timeout=30,
    )


def test_missing_plan_is_reported(tmp_path):
    r = run(tmp_path / "FINISH-PLAN.md")
    assert r.returncode == 1
    assert "MISSING" in r.stdout


def test_stale_plan_is_reported(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(PLAN)
    r = run(p, age_h=30)
    assert r.returncode == 1
    assert "STALE" in r.stdout
    assert "30 h" in r.stdout


def test_fresh_plan_is_not_stale(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(PLAN)
    r = run(p, age_h=2)
    assert "STALE" not in r.stdout


def test_overdue_undone_rows_listed_done_rows_skipped(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(PLAN)
    r = run(p)
    assert r.returncode == 1
    overdue = [l for l in r.stdout.splitlines() if "OVERDUE" in l]
    assert len(overdue) == 1, r.stdout
    assert "12-16" in overdue[0] and "MC: approve" in overdue[0]
    assert "AT4" not in r.stdout


def test_today_steps_printed(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(PLAN)
    r = run(p)
    today = [l for l in r.stdout.splitlines() if "TODAY" in l]
    assert len(today) == 2, r.stdout
    assert "AT5" in today[0] and "X9" in today[1]
    # A future row is neither overdue nor today.
    assert "X2" not in r.stdout or "NEXT" in r.stdout


def test_clean_plan_exits_zero_and_names_next_step(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(PLAN.replace("merge credential |", "merge credential DONE |"))
    r = run(p)
    assert r.returncode == 0, r.stdout
    assert "OVERDUE" not in r.stdout


def test_no_william_step_today_says_so(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(PLAN.replace("merge credential |", "merge credential DONE |")
                 .replace("search |", "search DONE |").replace("same day |", "same day DONE |"))
    r = run(p, today="2026-12-17")
    assert "NEXT" in r.stdout and "12-18" in r.stdout


def test_year_wrap_january_row_is_future_in_december(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text("| day | step | unblocks |\n|---|---|---|\n| 01-02 | Y1: new year step | Y |\n")
    r = run(p, today="2026-12-30")
    assert "OVERDUE" not in r.stdout
    assert "NEXT" in r.stdout and "01-02" in r.stdout


def _plan(tmp_path, body):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text("| day | step | unblocks |\n|---|---|---|\n" + body)
    return p


def test_leap_day_row_is_parsed(tmp_path):
    r = run(_plan(tmp_path, "| 02-29 | L1: leap step | L |\n"), today="2024-03-01")
    assert "OVERDUE" in r.stdout and "L1" in r.stdout
    assert r.returncode == 1


def test_not_done_is_not_done(tmp_path):
    r = run(_plan(tmp_path, "| 12-16 | R1: review | NOT DONE |\n"))
    assert "OVERDUE" in r.stdout and r.returncode == 1


def test_lowercase_done_in_step_text_is_not_a_mark(tmp_path):
    r = run(_plan(tmp_path, "| 12-16 | R2: run once MC is done | X |\n"))
    assert "OVERDUE" in r.stdout


def test_table_without_leading_pipes(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text("day | step\n--- | ---\n12-16 | R3: no-pipe row\n")
    r = run(p)
    assert "OVERDUE" in r.stdout and "R3" in r.stdout


def test_same_day_next_keeps_plan_order(tmp_path):
    r = run(_plan(tmp_path, "| 12-18 | Z review | Z |\n| 12-18 | A approval | A |\n"))
    nxt = [l for l in r.stdout.splitlines() if "NEXT" in l]
    assert nxt and "Z review" in nxt[0]


def test_only_overdue_rows_no_contradiction(tmp_path):
    r = run(_plan(tmp_path, "| 12-16 | R4: late | X |\n"))
    assert "OVERDUE" in r.stdout
    assert "no undone dated rows" not in r.stdout


def test_hook_mode_survives_unreadable_plan(tmp_path):
    r = subprocess.run([sys.executable, str(SCRIPT), "--hook", "--plan", str(tmp_path)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0
    assert "QF FINISH-PLAN" in r.stdout


def test_hook_mode_silent_when_qf_dir_absent(tmp_path):
    r = run(tmp_path / "nope" / "FINISH-PLAN.md", extra=("--hook",))
    assert r.returncode == 0
    assert r.stdout == ""


def test_hook_mode_never_fails_the_hook(tmp_path):
    (tmp_path / "qf").mkdir()
    r = run(tmp_path / "qf" / "FINISH-PLAN.md", extra=("--hook",))
    assert r.returncode == 0
    assert "MISSING" in r.stdout


UNPROVEN = "# QF finish plan\n\n**FINISHED 2026-12-22: signed by William.**\n\n| day | step |\n|---|---|\n| 12-15 | old step DONE |\n"
# The proof named here is the plan itself, so it exists wherever a test writes the plan.
FINISHED = UNPROVEN + "\nGOAL MET: FINISH-PLAN.md\nMEASURED 2026-12-16: 3 of 3 projects\n"


def test_a_finished_plan_is_quiet_in_the_hook_however_old(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(FINISHED)
    r = run(p, today="2027-01-20", age_h=700, extra=("--hook",))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_a_finished_plan_says_so_in_the_terminal(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(FINISHED)
    r = run(p, today="2027-01-20", age_h=700)
    assert r.returncode == 0 and "finished 2026-12-22" in r.stdout and "STALE" not in r.stdout


def test_a_row_added_after_finishing_is_still_reported(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(FINISHED + "| 12-23 | reopened step |\n")
    assert "OVERDUE: 12-23 reopened step" in run(p, today="2026-12-24", extra=("--hook",)).stdout
    assert "TODAY (William): 12-23 reopened step" in run(p, today="2026-12-23", extra=("--hook",)).stdout


def test_the_word_finished_elsewhere_does_not_count(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(PLAN + "\nStage 1 was FINISHED 2026-12-10. NOT FINISHED yet overall.\nFINISHED soon\n")
    assert "STALE" in run(p, age_h=30).stdout


def test_finished_without_proof_that_the_goal_is_met_is_reported(tmp_path):
    # 2026-12-24: the plan said FINISHED while its goal (projects at a professional standard) was not met.
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(UNPROVEN)
    r = run(p, today="2027-01-20", age_h=700)
    assert r.returncode == 1 and "GOAL NOT PROVEN" in r.stdout and "STALE" not in r.stdout
    hook = run(p, today="2027-01-20", age_h=700, extra=("--hook",))
    assert hook.returncode == 0 and "GOAL NOT PROVEN" in hook.stdout


def test_finished_without_proof_asks_for_the_next_steps_only_when_there_are_none(tmp_path):
    # 2026-12-22 to 2027-01-01: every session was told the goal wasn't proven, and nobody wrote the next dated steps.
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(UNPROVEN)
    for extra in ((), ("--hook",)):
        assert "write the next dated steps" in run(p, today="2027-01-20", age_h=1, extra=extra).stdout
    p.write_text(UNPROVEN + "\n| 01-25 | Manager: measure it | proof |\n")
    r = run(p, today="2027-01-20", age_h=1)
    assert "GOAL NOT PROVEN" in r.stdout and "write the next dated steps" not in r.stdout
    assert "NEXT: 01-25" in r.stdout


def test_proof_that_does_not_exist_is_reported(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(UNPROVEN + "\nGOAL MET: scores.md\n")
    r = run(p)
    assert r.returncode == 1 and "GOAL NOT PROVEN" in r.stdout and "scores.md" in r.stdout
    (tmp_path / "scores.md").write_text("MEASURED 2026-12-16: 3 of 3 projects pass their checks\n")
    assert run(p).returncode == 0


@pytest.mark.parametrize("text, why", [
    ("all projects look good", "no `MEASURED"),
    ("MEASURED 2026-12-16: 7 of 8 projects", "7 of 8"),
    ("MEASURED 2026-12-16: 8 of 8 projects\n- MEASURED 2026-12-16: 1 of 2 hosts", "1 of 2"),
    ("MEASURED 2026-12-16: 0 of 0 projects", "0 of 0"),
    ("MEASURED 2027-06-01: 8 of 8 projects", "still to come"),
    ("MEASURED yesterday: 8 of 8 projects", "yesterday"),
    # A result in another form must not be skipped because a good line stands next to it.
    ("MEASURED 2026-12-16: 8 of 8 projects\nMEASURED 2026-12-16: 7/8 hosts", "7/8 hosts"),
    ("MEASURED 2026-12-16: 8 of 8 projects\n  - **MEASURED 2026-12-16: 1 of 2 hosts**", "1 of 2 hosts"),
    ("MEASURED 2026-12-16: 8 of 8 projects\nMEASURED 2026-12-16 1 of 2 hosts", "1 of 2 hosts"),
])
def test_a_results_file_has_to_show_the_goal_is_met(tmp_path, text, why):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(UNPROVEN + "\nGOAL MET: scores.md\n")
    (tmp_path / "scores.md").write_text(text + "\n")
    r = run(p)
    assert r.returncode == 1 and "GOAL NOT PROVEN" in r.stdout and why in r.stdout


def test_an_unfinished_plan_is_not_asked_for_proof(tmp_path):
    p = tmp_path / "FINISH-PLAN.md"
    p.write_text(PLAN)
    assert "GOAL NOT PROVEN" not in run(p).stdout
