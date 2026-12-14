## 2026-12-14 — gitea_pr merge: a conflicted PR says "conflict", not "busy" (QF q90)

- Gitea answers a conflicted PR with the same "try again later" 405 as a busy server. After that reply the helper
  re-reads the PR; `mergeable: false` now stops at once with "conflict: … rebase onto origin/main" instead of
  retrying 3 times and reporting "Gitea still busy" (#732).
