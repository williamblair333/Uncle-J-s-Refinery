## 2026-12-06 — recall bench after upgrades (A1)

- Scores land in `bench/recall-history.jsonl` after every upgrade run; a drop alerts. By hand: `python3 scripts/recall_bench.py run --record-history` then `compare`. Off switch `recall-bench`.
