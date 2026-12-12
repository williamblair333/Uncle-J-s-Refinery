## 2026-12-12 — QF f17: PLAN copy drift

- The tracked PLAN.md is canonical. This PR fixes its stale "pack not written" line (protected path, so
  break-glass). The other half of f17, turning the stale review copy (review/quality-framework/PLAN.md, 202 lines)
  into a pointer, is the manager's: it's in the main checkout's review folder, which other sessions don't edit.
- Open choice for later: track the pack and the mapping in docs/quality-framework/.
