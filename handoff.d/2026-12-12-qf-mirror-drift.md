## 2026-12-12 — Enroll repos in push mirror checks

Add one `owner/name` per line to `config/qf-drift-mirrors.txt` after confirming the audit token has admin read on each repo. Run `bash scripts/qf-drift-audit.sh --check` to review differences without alerting. See the Drift audit section of `docs/RUNBOOKS.md` for remediation.
