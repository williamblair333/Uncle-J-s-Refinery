## 2026-12-12 — QF 3.4: the repo-log check runs after a failed re-check

- `docs/quality-framework/stage3/recheck/deploy/qf-recheck.yml`: the "verify the repo log" step now has
  `if: always()`. In anatomy-lab run 2074 / job 8029 the check step FAILed, so the job stopped and never
  compared `.quality/recheck-log.md` with the ledger. Now every run, pass or fail, checks the repo log.
  If the fetch step itself failed, this step also errors on the missing judge. That job is already failed.
- A deploy test pins `if: always()` to that step and to no other.
- Figure repositories keep their copy until it's re-copied.
