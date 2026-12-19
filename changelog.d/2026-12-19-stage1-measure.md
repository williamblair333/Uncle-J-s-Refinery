## 2026-12-19 — Stage 1 measurement script (T3 wait per PR, T5 spore builds, T4 proxy)

- `scripts/quality-framework/stage1_measure.py pull` reads merged PRs and their head-commit statuses from Gitea
  (GET only) into a 0600 cache under `~/.local/state/quality-framework/stage1-measure/`. Token: `QF_MEASURE_TOKEN`,
  `--token-file`, then `git credential fill`; none gives a one-line error, exit 2.
- `report` renders the T3/T5/T4/T6 tables from the cache and local logs, with no network and no token.
- T3 added wait = last QF-context finish minus the later of plain-CI finish and the QF final-run start.
  PRs whose final gate run is red are listed, not measured; break-glass and rerun columns are shown.
- Tokens must be one printable line, https only, no redirects; every failure is one line, exit 2.
