## 2026-12-26

- `surface-write-guard` now also drops `s|…|…|` and `s` commands joined by `;` before it looks for targets. A `[` in a pattern keeps the old answer there, because sed reads a delimiter inside brackets as text.
