## 2026-12-06 — CI: just must be on PATH for the test step (A11)

- **Fixed:** the pytest job installed just (pinned 1.40.0, sha256-checked) and added it to `$GITHUB_PATH`, but checked it only by full path in the same step, so nothing proved later steps could find it; tests needing just were skipped in CI ("just not installed"). A separate later step now runs `just --version` from PATH and fails the job if it's missing. A test pins that every job running pytest or just installs it, verifies the hash, exports the dir, and checks it in a later step (red on the old ci.yml).
