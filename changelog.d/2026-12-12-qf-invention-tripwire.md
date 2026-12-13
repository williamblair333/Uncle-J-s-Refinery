## 2026-12-12 — QF 3.5: invention tripwire in the figure gate

- `docs/quality-framework/stage3/figure/deploy/qf-figure.yml`, "figures" step: the gate scans every
  `figures/*/SOURCE.md` at HEAD, changed or not. If any is marked `invention: yes` in its front matter, it FAILs
  with a count only. Invention figures live under `inventions/`, which the invention guard keeps sessions out of. A
  marked figure under `figures/` is readable by any session, so it must not sit there. Figure names are never
  printed.
- This detects the mistake; it doesn't prevent it. CI runs after the push, so the misplaced figure is already on
  the branch. Prevention is the path rule plus the invention guard.
- Tests: the old "invention figures are skipped" case now FAILs (count 3, no names). An unchanged marked figure
  FAILs. A marked figure moved to `inventions/` passes. A body-only mention doesn't count. The legacy-move case
  with a marked figure now FAILs.
