## 2026-12-14 — host report: managed config drift (QF q82)

- `config/host-managed-config.txt` lists the config the Refinery manages on every host (~/.claude/CLAUDE.md,
  ~/.claude/settings.json, crontab). `scripts/host_report.py` hashes each entry on every run and compares them
  with a local baseline in gitignored `state/host-config-baseline/<host>.json` (0600).
- The report gets `config_checked` and `config_drift` (entry names only; hashes never leave the host).
  `--read-all` and the healthcheck host drift step warn `config changed: …`. `--accept-config` re-baselines.
