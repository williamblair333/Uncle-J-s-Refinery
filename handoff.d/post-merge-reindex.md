## 2026-12-27: false stale index after a docs merge

- `just health` failed with jcodemunch-index-stale after #1032, a docs-only merge. The hook skipped the code re-index, so the stamp stayed behind HEAD. It now runs after every pull.
