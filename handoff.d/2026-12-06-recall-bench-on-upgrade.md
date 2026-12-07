## 2026-12-06 — recall bench after upgrades (A1)

- Upgrade scores go to gitignored `state/recall-history.jsonl`. After a confirmed append, auto-maintain warns and alerts via Telegram when configured if any target drops more than five points from the previous run or falls more than ten points below the pinned baseline. Telegram summaries are HTML-escaped.
- `RECALL_BENCH_TIMEOUT` defaults to 1800 seconds per command. A timeout warns and maintenance continues. To run by hand, use `python3 scripts/recall_bench.py run --record-history`, then `python3 scripts/recall_bench.py compare` after the append confirmation. Add `recall-bench` to `state/disabled-features` to disable automatic runs.
