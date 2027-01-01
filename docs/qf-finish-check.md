# QF finish check

`scripts/qf_finish_check.py` reads the QF finish plan (`review/quality-framework/FINISH-PLAN.md`) and says
what has slipped. It answers BACKLOG q123 and STANDARDS item `qf-critical-path`: every QF manager session
works from a dated critical-path plan with William's steps first.

What it prints:

| Line | Meaning |
|---|---|
| `MISSING` | the plan file isn't there |
| `STALE` | the plan was last edited more than 24 h ago |
| `OVERDUE` | a dated row whose day has passed and isn't marked done |
| `TODAY (William)` | the steps dated today |
| `NEXT` | the next undone row, when nothing is due today |
| `GOAL NOT PROVEN` | the plan is marked finished, but no `GOAL MET:` line names a file whose measured results meet the goal. With no undone row left, it also asks for the next dated steps |
| `finished` | the plan is marked finished and no row is open (terminal only; the session-start hook prints nothing) |

A plan row is a markdown table row whose first cell is a day, `12-17` or `2026-12-17`. A row with no year
takes the year closest to today, so on 12-30 a `01-02` row counts as next year. A row is done when it holds
upper-case `DONE` (not `NOT DONE`), a check mark, `~~strikethrough~~` or `[x]`. Exit 1 on MISSING, STALE,
OVERDUE or GOAL NOT PROVEN, otherwise 0.

To end a plan, put a line in it that starts with `FINISHED` and the date, such as `**FINISHED 2026-12-22: signed.**`
The 24 h age check then stops. Undone rows are still reported. Delete the line if the work starts again.

Finished steps don't prove that the goal was reached. On 2026-12-22 the plan was marked finished while its goal, projects at
a professional standard, was not met, and William had to point that out. So a finished plan also needs a line such as
`GOAL MET: goal-scores.md`, a path taken from the plan's folder. Add it only when William has agreed that the goal is met and
the file holds the results he judged. The file needs one line for each part of the goal:

```text
MEASURED 2026-12-22: 8 of 8 projects pass their checks
```

A missing line, a date still to come, 7 of 8, or a `MEASURED` line in another form (7/8 in place of 7 of 8) keeps the plan at GOAL NOT PROVEN. The script can't tell whether the
numbers are true.

## Runbook

### Get inputs
- The plan: `review/quality-framework/FINISH-PLAN.md` in the main checkout. The QF manager writes it; it is
  gitignored, like the rest of `review/`.

### Install
Nothing to install. The script is stdlib Python 3 and ships with the Refinery. Two callers:
- The SessionStart hook in `.claude/settings.json` runs it with `--hook` in every Refinery session. In `--hook`
  mode it prints nothing when `review/quality-framework/` is absent (a worktree or a clean clone) and always
  exits 0, so it can't break session start.
- The QF manager's heartbeat cron runs `just qf-finish-check`.

### Configure
- Another plan file: `--plan PATH`. To test a date: `--today YYYY-MM-DD`.
- The 24 h limit is `STALE_HOURS` in the script; change it in a PR.

### Verify
- Terminal, in the main checkout: `just qf-finish-check`. A healthy plan prints a `TODAY` or `NEXT` line and
  exits 0. A late plan prints `OVERDUE` or `STALE` lines and exits 1. The same without just:
  `python3 scripts/qf_finish_check.py`.
- By hand: open the plan, find today's date in the first column, and check that every earlier row says DONE.
  The script's lines should match what you see.
- Tests: `.venv/bin/python -m pytest -q tests/test_qf_finish_check.py`.
- Browser: none; this is a local check with no web page.

### Undo
Delete the SessionStart entry that names `qf_finish_check.py` from `.claude/settings.json` (or revert the
PR). The script writes nothing, so there is no state to clean up.
