## 2027-01-02

- **The public mirror gets only tags whose commit is in main.** It pushed every tag in the checkout, so a tag on an unfinished branch would have published that branch. None has: the six tags on GitHub are old archives.
- **A mirror push that runs into its time limit is reported**, as is a missing `origin/main`.
- **The nightly drift audit names a finding again when its message wasn't delivered.** The next night said only "DRIFT persists". An audit that dies without an answer is now reported too.
- **The rate-limit check reports every failure of its own**, not only an unreadable feed. A warning printed beside `SENT` no longer counts as a failed send, which repeated the same alert every day. Sending has a limit of 5 minutes.
- **Offline copies of the venvs:** a damaged Python archive can't pass as proven, a stalled download ends after an hour, and the weekly job verifies one copy even when the other failed to build.
- The break-glass audit alerts when it can't open its lock file; the weekly digest keeps its guard counts when one old archive is unreadable; asking for a Telegram reply without keys is an error, not the end of the calling script.
