- `scripts/qf_finish_check.py` (`just qf-finish-check`) reads the QF finish plan and says when it is
  missing, more than 24 h old or has undone rows past their day, plus today's William step. A
  SessionStart hook runs it in the main checkout; it stays silent where `review/quality-framework/`
  doesn't exist. New STANDARDS item `qf-critical-path` (BACKLOG q123).
