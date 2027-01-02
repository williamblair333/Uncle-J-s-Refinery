## 2027-01-02

- **A health check that hangs is now reported.** The morning alert waited for it without a limit, so a hang meant no message at all. It gets 15 minutes (`QF_HEALTHCHECK_LIMIT`, in seconds).
- **A `<` or `&` in a failure line no longer loses the morning alert.** Telegram refuses such a message as broken HTML.
- **A log rotation that was cut off is finished by the next run.** Before, it reported an error every night and that log was never rotated again.
- `scripts/jcodemunch-reindex.sh` removes its temp file. Each run left one in `/tmp`.
