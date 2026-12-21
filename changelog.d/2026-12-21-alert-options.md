## 2026-12-21 — qf-alert.sh no longer sends options as messages

`scripts/qf-alert.sh --help` sent "--help" to William by Telegram and voice. An argument that starts with "-" now prints the usage line, exits 2 and sends nothing (q180).
