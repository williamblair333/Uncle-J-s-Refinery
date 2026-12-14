## 2026-12-14 — stack-alerts poll: sync only on a live stack the runner owns (QF f6)

- `scripts/stack-alerts-poll.sh` `sync_allowed`: with STACK_ALERTS_PR_MODE=0 the poller syncs only when the work dir and its
  `.venv` are owned by the running user (or STACK_ALERTS_SYNC_USER names that user); otherwise only the PR path runs.
  r2 (manager review): ownership, not a hard-coded username, so other hosts and a successor keep syncing.
- docs/RUNBOOKS.md "Stack-alert upgrades": the rule, the cutover (QF f6 run 2), the by-hand steps and the undo.
