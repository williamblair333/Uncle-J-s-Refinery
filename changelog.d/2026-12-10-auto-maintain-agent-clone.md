## 2026-12-10 — Agent clone for nightly maintenance

- Added opt-in PR-only maintenance in a standalone agent clone. The job checks
  clone cleanliness and branch history. It pushes to the agent fork and opens
  upstream PRs for guidance changes and lock updates.
- Added an operator runbook for moving the 03:00 cron and regression coverage
  using temporary Git clones.
