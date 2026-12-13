## 2026-12-12 — QF 3.4 re-check core landed; reviewer call next

- `docs/quality-framework/stage3/recheck/` holds the sampling, ledger and log code (design:
  `~/qf-drop/stage3/3.4-design.md`, approved by the QF manager).
- Next: the reviewer call (Heretic through Stage 2's `review.py` transport), then the anatomy-lab side. That covers
  tracking `numerals.json` with a pin to evidence.toml, the evidence gate comparing it with the rebuild, the exploded-FIG
  label check in code, `recheck.yml` by break-glass, and `just recheck-log`.
- Known limits (README): renamed figures count as new; a PR dropping every figure after a FAIL passes
  `no-figures` (the FAIL stays forced on those figures in the next PR).
- These tests aren't in CI (CI runs only `tests/`, the same as Stage 2's). Run them by hand:
  `.venv/bin/python -m pytest -q docs/quality-framework/stage3/recheck/test_recheck.py`.
