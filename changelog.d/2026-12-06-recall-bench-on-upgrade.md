## 2026-12-06 — recall bench runs after each stack upgrade (A1)

- After re-indexing, auto-maintain records recall in gitignored `state/recall-history.jsonl` and compares scores only after that run confirms an append. Each command uses `RECALL_BENCH_TIMEOUT` (default 1800 seconds). Timeouts log a warning and maintenance continues.
- A drop of more than five percentage points from the previous run or more than ten points below the pinned baseline logs a warning and sends an HTML-escaped alert when Telegram is configured. Dry runs log the intended bench run. Add `recall-bench` to `state/disabled-features` to turn it off.
