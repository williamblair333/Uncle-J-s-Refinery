## 2027-01-02: audits that stop are noticed

- `check_audit_runs` in `healthcheck.sh` holds the list of audits. A new unattended audit needs a line there: its cron tag, its off switch, the file each finished run writes, and the days it may be old.
