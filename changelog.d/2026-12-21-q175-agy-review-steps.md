## 2026-12-21 — agy reviews may take 45 tool steps, and the log says which task ran (q175)

- `DELEGATE_AGY_REVIEW_MAX_STEPS` defaults to 45 (was 25). Since 12-14 the old cap stopped 11 reviews while they were
  still reading files, 7 of them within 160 s of a 600 s allowance, and none gave a usable answer. The 600 s timeout
  still ends a runaway review.
- `state/delegate.jsonl` records `task` for agy calls: `light`, `code`, `hard`, `review` or null. No prompt text.
