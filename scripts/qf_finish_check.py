#!/usr/bin/env python3
"""Say what the QF finish plan has let slip (BACKLOG q123, STANDARDS qf-critical-path).

Reads review/quality-framework/FINISH-PLAN.md and prints:
  MISSING / STALE   the plan is absent, or last edited more than 24 h ago
  OVERDUE           a dated row whose day has passed and is not marked DONE
  TODAY             the William steps dated today
  NEXT              the next undone row, when nothing is due today
  GOAL NOT PROVEN   the plan is marked finished, but no line names a file whose measured results meet its goal

Plan rows are markdown table rows whose first cell is a day: `| 12-17 | step | unblocks |`
(MM-DD or YYYY-MM-DD). A row counts as done when it contains DONE, a check mark or
strikethrough. Exit 1 when anything is MISSING, STALE, OVERDUE or GOAL NOT PROVEN, else 0.
A line starting `FINISHED YYYY-MM-DD` (bold is fine) ends the plan: its age no longer matters, but undone rows still count.
It also needs a line `GOAL MET: <file>`, the file's path taken from the plan's folder. That file needs a line
`MEASURED YYYY-MM-DD: N of N <what was measured>` for each part of the goal; 7 of 8 is not met,
and neither is a file with a MEASURED line in any other form (`7/8`).
--hook: print nothing when the plan's folder doesn't exist (a host without QF) or the plan is finished, and always exit 0.
"""
from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path
import re
import sys
import time

DEFAULT_PLAN = Path(__file__).resolve().parents[1] / "review/quality-framework/FINISH-PLAN.md"
STALE_HOURS = 24
DAY_RE = re.compile(r"^(?:(\d{4})-)?(\d{2})-(\d{2})$")
# Upper-case DONE only, so step text like "once MC is done" is not a mark; "NOT DONE" is not done.
DONE_RE = re.compile(r"(?<!NOT )\bDONE\b|✅|✓|~~|\[[xX]\]")
FINISHED_LINE = "QF FINISH-PLAN finished"
FINISHED_RE = re.compile(r"^(?:\*\*)?FINISHED (\d{4}-\d{2}-\d{2})\b", re.M)
GOAL_RE = re.compile(r"^GOAL MET: (\S+)", re.M)
MEASURED_RE = re.compile(r"^(?:[-*] )?MEASURED (\S+): (\d+) of (\d+)\b", re.M)
# Any line that starts with the word, whatever mark-up stands before it, so a result in another form isn't skipped.
MEASURED_LINE_RE = re.compile(r"^[^\w\n]*MEASURED\b.*", re.M)


def proof_problem(proof: Path, today: dt.date) -> str:
    """Why this results file doesn't show the goal is met; empty when it does."""
    if not proof.is_file():
        return f"{proof.name} doesn't exist"
    text = proof.read_text(encoding="utf-8", errors="replace")
    for line in MEASURED_LINE_RE.findall(text):
        if not MEASURED_RE.match(line):
            return f"{proof.name} has a result that isn't in the form `MEASURED YYYY-MM-DD: N of N`: {line.strip()[:80]}"
    results = MEASURED_RE.findall(text)
    if not results:
        return f"{proof.name} has no `MEASURED YYYY-MM-DD: N of N` line"
    for day, met, total in results:
        try:
            measured = dt.date.fromisoformat(day)
        except ValueError:
            return f"{proof.name} has a result with the date {day}"
        if measured > today:
            return f"{proof.name} has a result dated {day}, which is still to come"
        if int(met) != int(total) or int(total) == 0:
            return f"{proof.name} says {met} of {total} on {day}"
    return ""


def _row_date(cell: str, today: dt.date) -> dt.date | None:
    m = DAY_RE.match(cell.strip())
    if not m:
        return None
    year, month, day = m.group(1), int(m.group(2)), int(m.group(3))
    if year:
        try:
            return dt.date(int(year), month, day)
        except ValueError:
            return None
    # No year: take the year that puts the day closest to today (on 12-30, 01-02 is next year).
    options = []
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            options.append(dt.date(y, month, day))
        except ValueError:  # 02-29 outside a leap year
            pass
    if not options:
        return None
    return min(options, key=lambda d: abs((d - today).days))


def parse_rows(text: str, today: dt.date) -> list[tuple[dt.date, str, bool]]:
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if "|" not in s:
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        day = _row_date(cells[0], today)
        if day is None:
            continue
        step = cells[1] if len(cells) > 1 else ""
        rows.append((day, step, bool(DONE_RE.search(s))))
    return rows


def check(plan: Path, today: dt.date, now: float) -> tuple[list[str], bool]:
    if not plan.exists():
        return [f"QF FINISH-PLAN MISSING: {plan} (write the dated critical path before other work)"], True
    lines, bad = [], False
    text = plan.read_text(encoding="utf-8", errors="replace")
    finished = FINISHED_RE.search(text)
    rows = parse_rows(text, today)
    age_h = (now - plan.stat().st_mtime) / 3600
    if age_h > STALE_HOURS and not finished:
        lines.append(f"QF FINISH-PLAN STALE: last edited {age_h:.0f} h ago (>{STALE_HOURS} h); rewrite it")
        bad = True
    if finished:
        proof = GOAL_RE.search(text)
        why = proof_problem(plan.parent / proof.group(1), today) if proof else "no `GOAL MET: <file>` line"
        if why:
            lines.append(f"QF FINISH-PLAN GOAL NOT PROVEN: marked finished {finished.group(1)}, but {why}. "
                         "The steps are done; don't tell William the goal is met"
                         + ("" if any(not done for _, _, done in rows) else "; write the next dated steps in the plan"))
            bad = True
    for day, step, done in rows:
        if day < today and not done:
            lines.append(f"QF FINISH-PLAN OVERDUE: {day:%m-%d} {step} (not marked DONE)")
            bad = True
    todays = [(d, s) for d, s, done in rows if d == today and not done]
    for day, step in todays:
        lines.append(f"QF FINISH-PLAN TODAY (William): {day:%m-%d} {step}")
    if not todays:
        # sorted() is stable: rows on the same day keep the plan's order.
        future = sorted(((d, s) for d, s, done in rows if d > today and not done), key=lambda r: r[0])
        if future:
            lines.append(f"QF FINISH-PLAN NEXT: {future[0][0]:%m-%d} {future[0][1]} (no William step today)")
        elif finished:
            if not lines:
                lines.append(f"{FINISHED_LINE} {finished.group(1)}")
        else:
            lines.append("QF FINISH-PLAN: no undone rows dated today or later; add the next dated steps")
    return lines, bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    ap.add_argument("--today", type=dt.date.fromisoformat, default=None, help="YYYY-MM-DD (tests)")
    ap.add_argument("--hook", action="store_true", help="silent without a QF folder; always exit 0")
    a = ap.parse_args(argv)
    if a.hook and not a.plan.parent.is_dir():
        return 0
    try:
        lines, bad = check(a.plan, a.today or dt.date.today(), time.time())
    except OSError as e:  # a directory, unreadable file or vanished path: report, never break a hook
        lines, bad = [f"QF FINISH-PLAN UNREADABLE: {a.plan} ({e.__class__.__name__})"], True
    if a.hook and lines[0].startswith(FINISHED_LINE):
        return 0
    print("\n".join(lines))
    return 0 if a.hook else int(bad)


if __name__ == "__main__":
    sys.exit(main())
