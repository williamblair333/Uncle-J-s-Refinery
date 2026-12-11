## 2026-12-10 — QF break-glass audit: repo list in config/qf-audit-repos.txt

- The nightly audit read two hardcoded owners. It now reads `config/qf-audit-repos.txt` (one owner per line, repos, optional scoped-required glob); same defaults. A missing, empty or malformed file fails with an alert instead of auditing nothing. `QF_AUDIT_REPOS` still overrides the bill repos; `QF_AUDIT_REPOS_FILE` picks another file. Needed so the real 05:40 cron covers AT7-B's test repo for its window.
- r2: a duplicate owner line now fails with an alert before any audit runs.
