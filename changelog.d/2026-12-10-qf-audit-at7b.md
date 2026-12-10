## 2026-12-10 — QF audit: AT7-B test repo in the nightly break-glass audit

- `config/qf-audit-repos.txt`: bill line gets `qf-at7b-canary` for the AT7-B window, so the real 05:40 cron must flag its break-glass merge. Removed at teardown.
- The default-repos test reads bill's line from the config (it pinned the list and would break on every test-window change).
