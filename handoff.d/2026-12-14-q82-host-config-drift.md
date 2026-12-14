## 2026-12-14 — q82

- After merge, on each host: the next nightly run creates the baseline. Every install.sh / doctor --fix / cron
  install then shows as drift until `python3 scripts/host_report.py --accept-config`: intended.
- STANDARDS host-drift: managed config now covered alongside the commit report.
