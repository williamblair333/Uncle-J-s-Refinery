## 2026-12-28: docs search by meaning, measured

- The nightly run built embeddings for 41 of the 45 docs indexes and skipped four. Results are in `STANDARDS.md` (retrieval-recall-bench) and `bench/recall-history.jsonl`.
- Heretic answering from the docs went from 4 to 9 of 10 right (`docs/DELEGATION-CARDS.md`). On 20 new questions it got 12, below the bar for building a tool; search misses the section in 5 of the 8 others (`docs/PRIORITIES.md`, item 4).
- `tests/test_memweave_search.py` told the installed memweave package from our `scripts/memweave` folder by name only. Fixed, with a test.
