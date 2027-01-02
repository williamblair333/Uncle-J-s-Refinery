## 2027-01-02: nightly jobs that could fail unheard

- A second look at ten unattended scripts found three to repair: the morning health alert, the log rotation and the code index refresh. See the changelog entry.
- Looked at and left as they are: `ci_red_alert.py` counts a stopped Gitea as offline on purpose, and `dream-pull.sh` runs once a day, so its alert comes again the next day.
