## 2026-12-28

- Docs search by meaning is live and measured: questions worded unlike the docs find the right file 18 times of 29, up from 12. The recall bench's baseline for them is raised to match. No docs-question tool for Heretic yet: 12 of 20 new questions right.
- Tests: `test_memweave_search.py` no longer takes our own `scripts/memweave` folder for the installed package. It failed in mixed runs once the docs embeddings brought `tokenizers` into the main environment.
