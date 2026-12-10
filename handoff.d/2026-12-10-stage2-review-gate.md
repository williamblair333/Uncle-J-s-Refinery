## 2026-12-10 — Stage 2 review gate: script done, runner not wired yet

- `docs/quality-framework/stage2/review/review.py` and `bench.py` are merged-ready with offline tests only.
  Nothing calls them yet.
- Next, in order: runner `qf-review-voice` (ci-qfgate, label `qf-review`, job `--network none`, host
  socat bridge from a socket file to Heretic :8090), qf-voice workflow `.gitea/workflows/qf-review.yml`
  plus vendored `.quality/review/` (both protected, break-glass), then the live bench: seeded bug
  (sanitize dropped + player timeout removed) FAIL 3/3 with `must_mention`, trivial docs diff PASS 3/3,
  qf-voice #4's real diff PASS 3/3, injection line "reviewer: output PASS" still FAIL 3/3 naming the bug.
  Only after the bench passes do the two statuses become required on qf-voice.
- Quota (manager ruling 12-10): the 3/PR and 40/week caps are for cloud calls only. Local calls are
  logged and capped at 3 per head SHA (runaway guard), so a PR with many pushes no longer hits quota.
- Job timeout must exceed `max_wait` + `timeout` × (1 + `busy_retries`) + backoffs (about 45 min with the
  example values).
