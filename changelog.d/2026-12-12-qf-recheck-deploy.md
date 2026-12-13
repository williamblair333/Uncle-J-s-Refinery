## 2026-12-12 — QF 3.4: re-check workflow template

- `docs/quality-framework/stage3/recheck/deploy/qf-recheck.yml` is the figure repo's re-check job, run on a
  repo-level `qf-review` runner with only `/run/qf-review` mounted. The judge (recheck.py, prompt, review.py,
  recheck.toml) comes from the PR's BASE commit. The head's figures, changed paths and log copy are data only.
  The job runs plan → check → check-log against `/run/qf-review/recheck.jsonl`.
- `recheck.example.toml`: local reviewer only, cloud caps 0. Deploy tests port Stage 2's confinement checks.
