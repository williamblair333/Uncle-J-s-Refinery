## 2026-12-21 — Collect host reports over SSH

The main PC can now run `scripts/host_report.py --fetch --collect` to gather checkout reports in parallel. This replaces Gitea uploads and fleet reads. Failed requests preserve the last report for healthcheck's stale warning.
