## 2027-01-01: two incidents closed, four left

- Both controls already existed in the gitea-infra and spore repos; the list didn't know them. The Drive check has no test of its own yet.
- Left: the Pi's Wi-Fi watchdog (only on the Pi), the credential guard on prose (strict on purpose), autark's run without a go, and Heretic's wrong release date.
- A second look at #1065 found that the audit log held only counts under cron. Fixed with a test.
