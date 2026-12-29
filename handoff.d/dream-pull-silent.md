## 2026-12-29: dream-pull alerts by Telegram only

- `scripts/dream-pull.sh` sets `QF_ALERT_VOICE=0` for its alerts. All 110 alerts spoken since 2026-12-19 were counted: 19 asked for nothing, 18 of them from nightly scripts, none after 12-21. The drift and break-glass audits can still speak outside quiet hours, on purpose: they report security findings.
