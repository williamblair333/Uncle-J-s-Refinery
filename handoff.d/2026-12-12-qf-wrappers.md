## 2026-12-12 — QF 3.5 wrappers

- Manager decisions 15:04: send from approved/ only (no out/ fallback), `~/qf-handoff` in both guard root lists,
  client timeout of 16 minutes or more, one ask per call.
- Codex wrote it to spec; the worker read send.py/client.py in full and ran everything on a real host: 345 pass.
  Red check: with both new root lines removed, the 3 shipped-roots guard tests fail.
- Not live until #691 is merged and set up (William's single sudo run, then the bot steps). The proof rows
  (send /deny + /approve, spend over-cap + $0) come after that.
- Still open for 3.5: `qf-approve` (copies checked outputs into `approved/FIGURE/SHA12/` 0444) and the wipe proof.
  Until it exists, qf-send refuses everything with "no approved copy".
