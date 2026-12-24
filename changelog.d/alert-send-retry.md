## 2026-12-23: a brief connection failure no longer loses a Telegram alert

- `scripts/qf-alert.sh` tries up to three times when the connection to Telegram never opened (DNS, connect or TLS
  failure). It doesn't retry a timeout, because Telegram may already have the message.
