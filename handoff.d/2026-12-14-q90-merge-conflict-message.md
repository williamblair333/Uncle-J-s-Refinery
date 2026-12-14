## 2026-12-14 — q90

- Checked only after a busy reply (Gitea computes mergeable asynchronously, so a pre-POST check could stop on a
  stale value). Covers merge and merge-when-ready.
