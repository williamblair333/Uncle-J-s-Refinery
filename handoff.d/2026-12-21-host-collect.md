## 2026-12-21 — Roll out host collection on the main PC

Verify batch SSH access and remote checkout paths for `config/hosts.txt`. Run `python3 scripts/host_report.py --fetch --collect` on the main PC and check the summaries for missing hosts. Preview with `--print-cron`, then use `--install-cron` there to replace the marked jobs. Retire obsolete jobs elsewhere. Live SSH and cron installation remain untested.
