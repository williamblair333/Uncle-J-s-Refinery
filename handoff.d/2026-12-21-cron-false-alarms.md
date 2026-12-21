## 2026-12-21 — cron false alarms

- The 07:00 health check and the 05:40 break-glass audit should be quiet on 12-22. If either still alerts, read `state/healthcheck-notify.log` or `state/qf-break-glass-audit.log`; retries are logged there.
