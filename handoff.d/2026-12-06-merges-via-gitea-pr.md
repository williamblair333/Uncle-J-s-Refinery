## 2026-12-06 — PR merge rule and raw-merge audit (A9)

- Use `python3 scripts/gitea_pr.py merge <n>` or `merge-when-ready` for routine PR merges. Use `break_glass.py` for the documented break-glass procedure. The audit flags `raw_merge` only for PRs merged into `main` at or after `2026-12-07T00:00:00Z` whose merge commit lacks both tools' marker lines. Existing break-glass flags still apply. The marker check serves as an honest-mistake detector. Anyone can type a marker, and a rebase or squash can carry it over.
