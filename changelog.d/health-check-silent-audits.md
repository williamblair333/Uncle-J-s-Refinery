## 2027-01-02

- **The health check says when a nightly audit stops running.** The drift audit, the break-glass audit, the rate-limit check, the public mirror push and the weekly digest only speak when they find something, so one that no longer ran looked like "all fine". More than 3 days without a finished run (9 for the weekly one) is a failure and reaches the morning alert. A cron line that has gone is a warning.
