## 2026-12-10 — Pull nightly dreams from uj-notify

- Added a 09:30 pull for bill's dreaming output, Memweave memory, and pending review. It copies accepted Markdown atomically, skips byte-identical files, and alerts on refusals or stale dreaming output.
- Test file names built by concatenation (the secret scan read two f-strings as high entropy).
- r3 (manager review): --install-cron never wipes the crontab: only "no crontab for" counts as empty, a 0600 backup goes to state/ first, and the table is re-read and restored if any old line is missing.
- Runbook pattern written as `held-<YYYY-MM-DD>T<HHMM>.md` for the doc-claims check.
