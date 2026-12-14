## 2026-12-14 — q80

- Found by the manager after the 12-14 qfreinstall: check_handoff -> "handoff dir not approved" for the 3.5 proof copy.
- William runs `--archive-handoff` once (sudo) after merge to clear it. Agents must not touch ~/qf-handoff (invention guard).
- Lesson (worker): q78 should have walked reinstall/undo against the handoff copies before shipping.
- r2: the archive is ~/qf-handoff-archive (guarded by both root lists). Lesson: moving guarded content means checking the
  guard root lists, not only file modes.
