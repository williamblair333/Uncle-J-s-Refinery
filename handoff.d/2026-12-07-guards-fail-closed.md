## 2026-12-07 — Guard off switches and recovery

Use the Guard off switches runbook to apply or verify the settings on hosts with manually registered guards. A switch file bypasses the matching guard on its next invocation, and removing the file turns it back on. Keep the dated settings backups so the helper can undo its changes.

The dcup guard stays fail-open on purpose: it is a port-registry check, and a moved dcup checkout must not block every Bash call.
