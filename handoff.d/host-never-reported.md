## 2026-12-25: a listed host that never reported is now visible

- The nightly collection had failed for one listed host on every recorded try, and the health check never mentioned it. It now does, with the last error.
- After the merge: run `python3 scripts/host_report.py --fetch --collect` once, so the status file exists before the next nightly run.
- Open: the Pi isn't in `config/hosts.txt`.
