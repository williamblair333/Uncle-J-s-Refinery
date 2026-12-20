## 2026-12-20 qf-drift-list-onboard

`config/qf-drift-repos.txt` gains the 20 `drift_list_add` repos from the qfonboard tier manifest. Until
`bash scripts/qf-drift-audit.sh --update-baseline` runs once (William), they report "no baseline".
`physical_security_project` is in `exempt` in `config/qf-onboard.toml` (empty repo; the archive re-check skipped it).
Per-repo `.quality/tier` PRs (25 repos, all `sketch`) are separate.
