## 2026-12-07 — Hook path migration covered by tests

The regression tests exercise the three hook installers with current and legacy settings in temporary checkout copies. They verify marker-based replacement and removal, byte-identical reinstalls, and the checkpoint guard in the main checkout and a linked worktree.
