## 2026-12-17 — Telegram gateway: secrets file and work root settings (QF X2a prep)

- `scripts/telegram-gateway-poll.sh` reads its credentials through `uj_paths`. It uses `UJ_SECRETS_FILE`
  when that's set, and `PROJ_ROOT/.env` otherwise, as before.
- The new optional `QF_TELEGRAM_WORK_ROOT` sets where inline `/work` runs and where skill promotion
  writes. It must be an absolute, existing, non-symlink directory, separate from the gateway checkout.
  A bad value stops the run before polling. When it's unset, nothing changes.
- Review fixes: a set `UJ_SECRETS_FILE` must be a trusted regular file (no symlink, owner = gateway user or root,
  not group/world-writable) or the run stops; skill promote refuses symlinks under the work root; elevated agents
  must use the work root; `UJ_STATE_DIR` is ignored by the gateway, as before.
- Round 3: elevated agents are validated before getUpdates (which moved into the embedded Python; the token still goes to curl on stdin); the secrets file directory must be trusted too.
