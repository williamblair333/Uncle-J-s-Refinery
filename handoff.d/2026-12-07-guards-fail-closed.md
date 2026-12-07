## 2026-12-07 — Guard off switches and recovery

Use the Guard off switches runbook to apply or verify the settings on hosts with manually registered guards. A switch file bypasses the matching guard on its next invocation, and removing the file turns it back on. Keep the dated settings backups so the helper can undo its changes.

The dcup guard stays fail-open on purpose: it is a port-registry check, and a moved dcup checkout must not block every Bash call.

Round 2 uses the settings-adjacent `*.fail-closed-history.jsonl` for undo and reports which hook entries it skips when their current values differ from the recorded changes.

Round 3 uses only applied history entries for undo and coverage baselines, requires `--accept-lower` to reduce coverage, and documents matcher and switch limitations in the runbook.
