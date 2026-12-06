## 2026-12-06 — host-status push (q60)

- After merge: on dma64 run `python3 scripts/host_report.py --print-cron`, then `--install-cron`, then `--push` and `--read-all` to verify. lvo-330 and tc-vmh-03 by hand (commands in RUNBOOKS "Host report"). Wiring `--read-all` into dma64's health check is a follow-up. The cron entries live in a marked block; remove the block to undo.
