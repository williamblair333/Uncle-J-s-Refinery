## 2026-12-14 — qf-approver setup: undo archives the handoff copies (q80)

- `--undo` moves `~/qf-handoff` into `~/qf-handoff-archive/<time>` (as bill, seal kept, sha256 manifest beside it, checked
  after the move). A new chain has no approval rows for old copies, so the nightly check_handoff called each "not approved".
- r2 (manager review): the archive root is listed in config/invention-roots.txt and config/action-guard-roots.txt, so the
  copies stay behind the same guards (r1 archived to an unguarded qf-drop path). Red tests for both guards.
- `--archive-handoff` does only that step (one sudo run for the copy left by the 12-14 reinstall).
