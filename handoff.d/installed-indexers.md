## 2026-12-25: tests for the installed indexers

- `tests/test_installed_indexers.py` uses its own HOME and index folders, so your real indexes aren't touched. In a worktree it uses the main checkout's `.venv`.
- If the graph test fails after an upgrade, the compact format has changed: update the parsing advice in `docs/ROUTING-REFERENCE.md` too.
- The incident list is down to 16 without a control. The desktop logout of 2026-11-23 is covered by autark's own `tests/test_lab_safety.py`.
