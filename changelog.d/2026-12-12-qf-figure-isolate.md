## 2026-12-12 — QF figure workflow: the PR's figure program can't touch the measuring tools

- The build runs in two phases. In phase A, `builder` runs only the figure's own program, which exports
  `solids.json`. Builder is then killed and checked gone. Root validates `solids.json` (a regular file, at most
  64 MiB, a JSON list or object) and copies it into a fresh measure dir. In phase B, `qfgate` runs FreeCAD,
  `patent-sheet.py` and Chrome from a root-owned, read-only copy of BASE's `scripts/`, with its own HOME and TMPDIR.
  qfgate's leftover processes are killed before the gate reads the measure dir.
- The build wrappers' sha256 are pinned in the template. A PR that changes `to-cad.sh` or `patent.sh` gets ERROR,
  and so does a BASE that has drifted.
- Behavioural tests plant a figure program that rewrites `patent-sheet.py` and drops `chrome` on PATH and in HOME.
  Neither runs, and the measured outputs come from BASE's tools.
- Residual limit: a parser exploit in FreeCAD or Chrome running as qfgate could still forge that figure's outputs.
  It can't rewrite the root-owned gate or tooling.
