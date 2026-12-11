## 2026-12-10 — Agent clone for nightly maintenance

- Added opt-in PR-only maintenance in a standalone agent clone. The job checks
  clone cleanliness and branch history. It pushes to the agent fork and opens
  upstream PRs for guidance changes and lock updates.
- Added an operator runbook for moving the 03:00 cron and regression coverage
  using temporary Git clones.
- r2 (manager review): a busy uv-lock lock skips only the uv steps (the rest of the night runs, recall bench still only after an upgrade); internal settings derive only from the two public switches after the env file, then readonly; skill-draft loop reads /dev/null.
