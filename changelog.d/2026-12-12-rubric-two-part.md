## 2026-12-12 — engineering-bar rubric split into hygiene and code quality

- After a calibration run (Codex scored GNU hello, pipx, kernel bootconfig and three of our repos, cold), `docs/ENGINEERING-BAR.md` now judges hygiene rows by script and code-quality rows by a reviewer. The bar is met when hygiene passes and code quality averages 2 or more. Shallow-history rows are "not judged", never 0.
