## 2026-12-12 — QF evidence gate: exploded views and tracked numerals

- checks.json now carries `moved` and, per view, `exploded` and `labels`. The gate FAILs when a label isn't in the
  numerals map, when parts move with no exploded view, when an exploded view lacks a labelled numeral, and when a
  view is exploded although nothing moves. Sheets label a capped number of parts, so this is checked by code.
- `check --tracked-numerals` compares a figure's tracked `numerals.json` with the canonical map from the rebuild.
  Hand-editing the file and the manifest hash together still FAILs. `write --numerals-out` writes the canonical file.
- Figure repos must re-vendor the gate together with a `patent-sheet.py` that writes the new checks.json.
