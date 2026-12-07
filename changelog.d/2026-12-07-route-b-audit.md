## 2026-12-07 — Route B gate audits

The break-glass audit flags merged PRs that changed gate files when a matching gate status was green at merge time. The nightly drift audit compares governed gate copies on main with the Refinery source and reports added, removed, and changed paths.

Round 2 adds rename evidence, listing coverage alerts, repository-specific status checks, finding-level acknowledgments, and executable and symlink mode checks for vendored gates.
