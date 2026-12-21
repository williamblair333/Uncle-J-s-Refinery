## 2026-12-21 — Protect worktrees pinned by launchers

Worktree cleanup keeps checkouts referenced by absolute path in `~/qf*`. Repeat `--pins GLOB` to select other launcher files. Unreadable files trigger a preview warning and block removal.
