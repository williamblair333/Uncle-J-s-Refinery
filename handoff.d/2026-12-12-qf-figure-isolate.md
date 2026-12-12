## 2026-12-12 — B1b build isolation (blocker before 3.4/3.6 proofs)

- After merge: B2 copies the template verbatim to anatomy-lab with `figures/memweave/numerals.json` (break-glass).
  B2's CI is the first live run of qfgate measuring, so check FreeCAD and Chrome work with qfgate's fresh HOME/TMPDIR.
- If a figure repo changes `scripts/to-cad.sh` or `scripts/patent.sh`: update the template's phase commands and
  `TOCAD_SHA256` / `PATENT_SH_SHA256` first, then re-copy.
