## 2026-12-12 — QF 3.4: re-check reviewer call (numerals only)

- `recheck.py check` runs check N (37 CFR 1.84(p)(5): the numeral map ⇔ the parts SOURCE.md names) on each
  sampled figure through Stage 2's `review.py` transport and quota ledger (gate `recheck`). Exploded view and
  margins moved to the 3.3 evidence gate as code.
- Before any model call it refuses a pinned `numerals.json` that doesn't match evidence.toml, symlinked inputs and a
  missing SOURCE.md. The draw comes from the ledger, not the plan file. Reasons go only into the ledger.
- 111 tests, with a fake reviewer over a Unix socket.
