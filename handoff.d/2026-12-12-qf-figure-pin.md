## 2026-12-12 — figure workflow pin (B1)

- After merge, copy the template verbatim to anatomy-lab `.gitea/workflows/qf-figure.yml` together with
  `figures/memweave/numerals.json` (B2, break-glass). anatomy-lab PR-A (the patent-sheet checks.json change) must be
  merged first, so BASE already has the new script.
- To bump the gate: set `GATE_COMMIT` and `GATE_SHA256` in the template, then re-copy. The deploy test proves the
  pair against this repo's history.
