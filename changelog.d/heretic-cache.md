## 2026-12-27

- Heretic keeps at most 2 GB of saved prompts in memory (`--cache-ram`, set by `HERETIC_CACHE_MB`); llama.cpp's default is 8 GB. The cache was full and so was the machine's swap, and Heretic wrote 1.5 tokens a second instead of about 11. With the cap its private memory fell from 10.6 to 4.3 GB and the machine's available memory rose from 25.3 to 31.8 GB, at the same speed. `tests/test_heretic_compose.py` fails when the cap goes missing.
- `docs/DELEGATION-CARDS.md`: Heretic found every planted fact in texts of up to 28,000 tokens (88 of 88 questions), and of 60,000 and 120,000 with a larger window (22 of 22).
- The cap is a memory saving, not a proven cure: the speed had already come back when old folders left `/tmp`.
