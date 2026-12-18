- q128 agent cron catch-up merged -> after it reaches agent's runner (next 03:00 update), William runs ~/qfq128 (adds the @reboot + */5 lines to agent's crontab; check/apply/rollback). Verify after an overnight shutdown: ~agent/.local/state/cron-catchup.log shows "down ... -> ..." and the morning runs.
  Not fixed (noted): JOB_LOCKS probes ROOT/state, not UJ_STATE_DIR (advisory only; the job's own lock is the guard); due_in uses naive local times (pre-existing).
  Runbook updated (docs/RUNBOOKS.md, Cron catch-up, 'As agent').
