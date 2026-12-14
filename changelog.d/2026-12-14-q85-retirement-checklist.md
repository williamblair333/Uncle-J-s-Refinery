## 2026-12-14 — retirement checklist and `just retire` dry run (QF q85)

- `docs/RETIREMENT.md`: stop crons, stop units, revoke tokens, update HANDOFF, write the memweave note, archive
  the repo, with by-hand commands and the undo.
- `scripts/retire_check.py` / `just retire <dir>`: read-only dry run, one DONE/TODO/MANUAL/UNKNOWN line per step;
  exit 1 while anything is TODO. Matching lines are named by line number only, never quoted.
