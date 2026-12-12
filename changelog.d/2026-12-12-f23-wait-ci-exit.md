## 2026-12-12 — gitea_pr wait-ci: exit 0 only on success (f23)

- `scripts/gitea_pr.py wait-ci` printed `failure` and exited 0, so `wait-ci && merge` chains trusted a red CI
  (manager found it on spore #59). It now exits 1 on `failure`, `error` and `warning`, and 0 only on `success`.
  DEADLINE is still 1. RUNBOOKS states the exit codes.
