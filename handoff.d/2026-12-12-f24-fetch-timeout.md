## 2026-12-12 — f24 follow-up: network timeouts

- The first live branch sweep (batch 1 of 6) was refused: "fetch timed out after 5 seconds". Tests used a local
  origin, so they never saw a slow fetch. The new test spies on the subprocess timeout and fails if it's set back
  to 5. No branch was deleted before the fix.
- After merge: run the sweep batches (list in ~/qf-drop/branch-sweep-2026-12-12.txt, 160 names).
