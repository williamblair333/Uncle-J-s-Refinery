## 2026-12-07 — Route B canary audit coverage

The nightly drift audit reads governed gate copies from config/qf-drift-vendored.txt, which includes qf-canary/qf-restore-canary. Use a break-glass PR to sync a stale copy from the Refinery main branch. The break-glass audit checks Route B status contexts by default and accepts repeatable --gate-context overrides.
