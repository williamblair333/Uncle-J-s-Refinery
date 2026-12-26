## 2026-12-25

- Tests hold how CI handles a short network outage: a download step tries again, gives up after a few tries, and every job has a time limit. On 2026-11-30 an outage of about 20 minutes turned healthy pull requests red and hung a job for over 45 minutes. The steps already did this, but no test would have noticed if one stopped.
- A test starts agy's web server in the real jail and fails if it stops or prints something agy can't read, as on 2026-11-07. It runs only where agy has been used.
