## 2026-12-10 — QF Stage 2 review: judge check and full findings in the log

- Both fetch steps check for the base judge immediately after extracting the archive and exit 2 if it is missing.
- Both review commands write `in/result.json`. The final step always runs and prints findings, expert notes,
  and design sections where applicable. If no result exists, it prints `no review result` and exits 0.
- Deployment lint checks the judge guard, output flag, and final step configuration, and runs both log scripts
  with and without a result file.
- `bill/qf-voice` is off the `--no-ci` list (required QF review checks since 2026-12-10); `test_merge_no_ci_repo_allowlist_entries` asserts it stays off.
