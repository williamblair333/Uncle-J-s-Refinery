## 2026-12-23: the QF finish check goes quiet once the plan is finished

- `scripts/qf_finish_check.py` no longer calls a finished plan stale at every session start. A line starting
  `FINISHED YYYY-MM-DD` in the plan ends it; dated rows added later are still reported.
