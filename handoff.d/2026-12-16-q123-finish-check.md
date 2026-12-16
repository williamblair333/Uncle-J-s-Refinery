- q123: every Refinery session started in the main checkout now prints the QF finish plan's
  state (MISSING/STALE/OVERDUE/TODAY/NEXT). Mark a finished plan row with DONE (or a check mark
  or strikethrough) or it reads OVERDUE the next day. The QF heartbeat should run
  `just qf-finish-check` (exit 1 when something is late).
