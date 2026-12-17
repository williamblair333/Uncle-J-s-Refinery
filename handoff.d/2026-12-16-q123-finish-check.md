- q123: every Refinery session started in the main checkout now prints the QF finish plan's
  state (MISSING/STALE/OVERDUE/TODAY/NEXT). Mark a finished plan row with upper-case DONE (or a
  check mark, strikethrough or [x]) or it reads OVERDUE the next day. The QF heartbeat should run
  `just qf-finish-check` (exit 1 when something is late). Runbook: docs/qf-finish-check.md.
