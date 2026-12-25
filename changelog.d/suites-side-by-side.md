## 2026-12-25

- **Fixed:** two full test runs at the same time no longer break each other. The sudo tests used the same container name, and the Telegram test looked at temp files of the other run. The message file for a plain Telegram text now follows `TMPDIR`.
