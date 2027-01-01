## 2027-01-01: two incidents closed, four left

- Both controls already existed in the gitea-infra and spore repos; the list didn't know them. The Drive check has no test of its own yet.
- Left: the Pi's Wi-Fi watchdog (only on the Pi), the credential guard on prose (strict on purpose), autark's run without a go, and Heretic's wrong release date.
- A second look at #1065 found that the audit log held only counts under cron. Fixed with a test.
- Correction to the note on #1109: the wider token pattern comes with `bash scripts/fix-guardrails-token.sh` after the pull. `refinery-doctor.sh --fix` does not install it.
- A second look at #1036 found that one PR's "merges by itself" switched the approval check off for the whole reply. It counts per PR now.
