## 2026-12-12 — QF 3.4 re-check live in anatomy-lab; repo-log check after FAIL

- B4 done: anatomy-lab #23 (judge) and #24 (workflow, blob edc8e1f6698d) merged; runner qf-review-anatomy (id 18)
  online; ledger probe as bill denied. Proof: #25 job 8029 `memweave FAIL unsure` (182 s Heretic call), #26 job
  8031 `memweave PASS` (44 s), check-log ok. Batch 2's parts paragraph was script-written from numerals.json, so it
  proves the pipeline, not drafting quality.
- This change: `if: always()` on the verify-repo-log step. After merge, re-copy the template into anatomy-lab
  (break-glass) together with turning on the required status `QF recheck / recheck (pull_request)`.
