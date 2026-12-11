## 2026-12-11 — QF 3.3 evidence gate (Refinery side)

`docs/quality-framework/gates/evidence_gate.py check|write --build-dir D --stem S [--manifest M]`, schema
`qf-evidence/2`. Prints one line: PASS / FAIL <field> / ERROR. Never prints file contents or part names. Not
wired into run_all.py; anatomy-lab's workflow calls it from Refinery main in the job image local/qf-figure:1.
- Scope cut on purpose: anatomy-lab `scripts/check-figure.py` (C1-C16) owns validity, watertightness (C5 per body),
  1.84 sheet rules, invention and cost. This gate owns reproducibility hashes, crossings = 0, the numeral mapping.
- Real data, memweave: two offline rebuilds give identical normalised STEP, STLs, SVG, numerals, and 100-dpi
  renders (pdftoppm 25.03.0); raw STEP/PDF bytes differ (header time, Chrome dates), hence the normalising.
- Reviews: Codex wrote v1; agy reviewed (8 findings); agy wrote v2; Codex reviewed (7 findings) and fixed. 52 tests.
