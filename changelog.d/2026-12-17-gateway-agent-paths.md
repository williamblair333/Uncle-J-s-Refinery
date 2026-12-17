## 2026-12-17 — Telegram gateway: secrets file and work root settings (QF X2a prep)

- `scripts/telegram-gateway-poll.sh` reads its credentials through `uj_paths`. It uses `UJ_SECRETS_FILE`
  when that's set, and `PROJ_ROOT/.env` otherwise, as before.
- The new optional `QF_TELEGRAM_WORK_ROOT` sets where inline `/work` runs and where skill promotion
  writes. It must be an absolute, existing, non-symlink directory, separate from the gateway checkout.
  A bad value stops the run before polling. When it's unset, nothing changes.
