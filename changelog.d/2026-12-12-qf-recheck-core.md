## 2026-12-12 — QF 3.4: random re-check core

- New `docs/quality-framework/stage3/recheck/`: `recheck.py` draws 1 in 5 changed figures per PR (at least 1),
  seeded with a 128-bit nonce the runner keeps in an append-only, flock'd ledger. The builder can't predict the
  draw, and amending commits doesn't re-roll it. Draws are sticky, a FAIL makes the next run check every figure,
  and a PR with no figure passes as `no-figures`.
- The repo copy `.quality/recheck-log.md` must be an exact render of the ledger's first L lines. A copy that's
  behind passes; an edited row, an extra row, or a rewritten or lost ledger fails `log-mismatch`.
- Prompt for the checker (Heretic): numerals vs description per 37 CFR 1.84(p)(5), exploded labels, sheet numbers.
  The reviewer call itself comes in a follow-up PR.
- After a Codex review: draws are recorded before reviews start, the sample is topped up when drawn figures leave
  the PR, a figure that last FAILED anywhere in the repo is always drawn, every ledger record is schema-checked,
  a torn ledger is refused, lines split on LF only, the log compares bytes, and `plan` never prints the nonce.
- 68 tests, synthetic only.
