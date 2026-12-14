## 2026-12-14 — qf-approver setup: undo archives the handoff copies (q80)

- `--undo` moves `~/qf-handoff` into `~/qf-drop/stage3/qf-handoff.<time>` (as bill, sha256 manifest checked after the
  move). A new chain has no approval rows for old copies, so the nightly check_handoff called each "not approved".
- `--archive-handoff` does only that step (one sudo run for the copy left by the 12-14 reinstall).
