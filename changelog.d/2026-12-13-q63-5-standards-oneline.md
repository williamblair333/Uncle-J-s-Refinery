## 2026-12-13 — SessionStart standards notice is one line (q63 item 5)

- `features/product-quality/standards_check.py --oneline`: counts, phase, top 3 gap ids, "say which gap your next item
  moves", and the command for the full list (`--all`, new). `features/product-quality/hooks/product-md-check.sh`
  uses it instead of the multi-line `--summary` (~1 KB in 88% of sessions, #564): autark 1192 -> 434 bytes,
  Refinery 957 -> 440.
