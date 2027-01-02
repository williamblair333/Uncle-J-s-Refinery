## 2027-01-02

- **The health check also notices an audit that breaks at its start.** Cron writes a missing script's error to the audit's own log, so the log looked fresh every night. The check now takes the date of the last finished run from the log's lines, not from the file's change time.
