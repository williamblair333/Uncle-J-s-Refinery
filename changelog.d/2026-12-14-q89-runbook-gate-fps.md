## 2026-12-14 — runbook gate: two false positives fixed (QF q89)

- An argv-list `["crontab", "-l"]` only reads the crontab; it no longer counts as a schedule.
- A cron line built with printf (`printf '23 4 * * * … 2>&1 %s\n' \`) no longer yields a schedule command with the
  format residue, so a runbook can name the real command.
- RUNBOOKS "Project retirement" gets the `### Runbook` heading the gate needs.
