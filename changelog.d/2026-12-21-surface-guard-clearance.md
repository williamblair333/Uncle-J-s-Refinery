## 2026-12-21 — The Bash write guard accepts pre-mortem clearance

- **Cause:** `edit-surface-guard` lets a session with valid pre-mortem clearance edit scripts and config, but
  `surface-write-guard` blocked the same write from Bash. Sessions that had done the pre-mortem were blocked anyway.
- **Fix:** both guards now read clearance through `hooks/pre-mortem-guard/clearance.bash`. Writes let through are
  logged as `ALLOWED surface-write-guard`. The block message now names `/pre-mortem`.
- **Never covered:** the clearance file itself, the guard off switches, and any command that could name the clearance file
- **Replayed on real commands, 2026-12-06 to 12-21:** of 344 blocks that still reproduce, 203 (59%) go away. All 105
  blocks in sessions without clearance stand.
- **Limit:** clearance records a time, not a file list, so a cleared session can write surface files its pre-mortem
  didn't name. The Edit tool already worked that way.
