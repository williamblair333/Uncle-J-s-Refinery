## 2026-12-21 — two false alarms from cron

- `scripts/healthcheck-notify.sh` adds `~/.local/bin` to PATH. Cron couldn't find `claude`, so both MCP checks failed at 07:00.
- `scripts/qf-break-glass-audit.sh` retries a failed audit after 20 s and 60 s, logs each retry, and alerts only if all three tries fail (q158).
