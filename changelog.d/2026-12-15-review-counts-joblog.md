## 2026-12-15 — Stage 2 review calls counted from the gate job log, no root step (QF f7, B route X)

- `docs/quality-framework/stage2/review/review.py` prints one constant line to stderr after each ledger append's
  fsync: `QF-COUNT v1 gate=<design|adversarial> reviewer=<local|cloud>`. stdout stays the one-line verdict.
- `scripts/qf_weekly_digest.py`'s "Stage 2 review calls" row now reads the QF review gate job logs through the Gitea
  API. It counts only exact QF-COUNT lines inside the step that runs review.py, caps reads at 200 jobs and 4 MiB a
  log, and says "counts unavailable" (never 0) on any error. It shows "counts from <date>" per
  `config/qf-review-repos.txt`, and "counts not started" until a repo's judge is re-copied.
- Removed `scripts/qf_review_counts.py`, its test and the root summarizer runbook. The sudo installer was dropped
  after three Codex NO-GO rounds: the manager decided on no root.
