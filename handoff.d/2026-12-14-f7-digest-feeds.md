## 2026-12-14 — f7 (4.4 feeds)

- The ledger summarizer goes live only through `~/qf-drop/council/qf-review-counts-sudo.sh` (21/21 in its container
  test). Its `SRC_SHA` is `PINNED_AFTER_MERGE` and must be set to the merged file's sha256 before William runs it.
- Live dry run on dma64 (W50): Refinery 0 runs; spore 21 (9 success, 12 failure); a2-canary-gates 3 failure;
  restore-canary 12 (7 success, 5 failure).
- Refinery's 0 gate runs may mean its PR statuses use a different context name than `QF gate B / *`. Check before
  reading it as "no gate ran".
