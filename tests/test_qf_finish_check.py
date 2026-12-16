"""q123: scripts/qf_finish_check.py reads the QF finish plan and says what is late."""
import os
from pathlib import Path
import subprocess
import sys
import time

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


def test_hook_mode_silent_when_qf_dir_absent(tmp_path):
    r = run(tmp_path / "nope" / "FINISH-PLAN.md", extra=("--hook",))
    assert r.returncode == 0
    assert r.stdout == ""


def test_hook_mode_never_fails_the_hook(tmp_path):
    (tmp_path / "qf").mkdir()
    r = run(tmp_path / "qf" / "FINISH-PLAN.md", extra=("--hook",))
    assert r.returncode == 0
    assert "MISSING" in r.stdout
