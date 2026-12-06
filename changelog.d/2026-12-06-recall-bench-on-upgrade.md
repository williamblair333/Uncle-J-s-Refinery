## 2026-12-06 — recall bench runs after each stack upgrade (A1)

- **Added:** after a stack upgrade, `scripts/auto-maintain.sh` runs `recall_bench.py run --record-history` right after the re-index, then the new `recall_bench.py compare`, which compares the last two history entries and exits 3 when any target dropped by more than `--max-drop` (default 0.05). A drop logs a WARN and sends a Telegram alert; failures never fail the maintenance run; DRY_RUN only logs. Off switch: `recall-bench`. 11 tests red before; 74 pass across recall and auto-maintain tests.
