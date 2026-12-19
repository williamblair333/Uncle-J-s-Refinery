## 2026-12-19 — Stage 1 measurements

- Re-render for the 12-21 review: `python3 scripts/quality-framework/stage1_measure.py report`. It uses the newest
  cache in `~/.local/state/quality-framework/stage1-measure/` (the 12-19 17:13Z pull was taken before X3 removed
  bill's Gitea credential).
- A fresh pull after X3 needs a read-only token: `QF_MEASURE_TOKEN=... stage1_measure.py pull`.
- The 17:13Z cache came from a scratch pull that stopped paging early on sort=recentupdate. Its spore count, 24,
  matches `git log`, so nothing looks dropped; the script itself now walks every page.
- The T4 figure is a proxy (run-log wall time of QF steps, from 12-16 only); T6 review minutes have no source.
