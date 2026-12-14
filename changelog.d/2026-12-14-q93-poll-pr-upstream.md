## 2026-12-14 — stack-alerts poll: PR mode opens the lock PR upstream and leaves the clone clean (QF q93)

- In PR mode, when `STACK_ALERTS_WORK_DIR` has an `upstream` remote, the poller passes
  `--upstream-repo <owner/name>` to `uv-lock-pr.py`. agent's fork clone used to send the PR to the fork.
  An `upstream` that isn't an HTTP(S) owner/name URL refuses the upgrade.
- In PR mode the poller restores `uv.lock` after its own `uv lock`, but only when the lock was tracked and clean
  beforehand. A dirty clone would stop the 03:00 PR-only auto-maintain run.
- New `scripts/agent-runner-update.sh <runner>`: agent's 03:00 line fast-forwards its runner checkout to main.
  It refuses changed tracked files and non-fast-forwards. Each failure logs and sends one Telegram alert.
- RUNBOOKS "Nightly maintenance in the agent clone" now describes the f6 run 2 layout:
  - agent's runner checkout and work clone, with no access to William's checkout;
  - which venv each job uses;
  - the token copy count;
  - setup and rollback.
- Poll treats a staged `uv.lock` change as dirty too. agent-runner-update fails and alerts when it can't read git status.
