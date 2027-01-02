## 2027-01-02: a broken audit no longer looks fresh

- `check_audit_runs` in `healthcheck.sh` reads the last dated line of a `.log`. A new audit with a log must start the line of every finished run with its date, like `2027-01-02 05:41:11`.
