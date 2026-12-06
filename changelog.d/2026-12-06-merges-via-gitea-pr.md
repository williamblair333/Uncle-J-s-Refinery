## 2026-12-06 — every merge goes through gitea_pr; the audit flags raw merges (A9)

- **Added:** the rule is in RUNBOOKS (gitea_pr checks CI, refuses stale or unmergeable PRs, and never re-sends a merge POST blindly; a raw merge is a POST to the merge endpoint from another tool, or the web UI's button). `gitea_pr.py` merges now carry `Merged-by: gitea_pr.py` (Gitea's `MergeMessageField`), and the break-glass audit flags `raw_merge` for a merge into main after 2026-12-06 whose merge commit lacks that line. 17 tests red before; 223 pass.
