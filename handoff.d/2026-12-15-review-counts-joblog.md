## 2026-12-15 — Stage 2 review calls from the gate job log (QF f7, B route X)

- The digest's "Stage 2 review calls" row now counts `QF-COUNT v1 …` lines in QF review gate job logs (Gitea API).
  There's no root step, unit or timer. The ci-qfgate ledger stays unread.
- Until a gated repo's `.quality/review/review.py` is re-copied from `docs/quality-framework/stage2/review/review.py`
  (break-glass) and its `from=` date is set in `config/qf-review-repos.txt`, the row says "counts not started".
  That's BACKLOG q102: qf-voice first, then anatomy-lab by its local route.
- qf-recheck doesn't print QF-COUNT; its ledger records draws, not reviewer calls (BACKLOG).
- Known limit: a log-format change in Gitea/act_runner shows up as a "review step not found in job N" note.
