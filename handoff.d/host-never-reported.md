## 2026-12-25: a listed host that never reported is now visible

- The nightly collection had failed for one listed host on every recorded try, and the health check never mentioned it. It now does, with the last error.
- After the merge: run `python3 scripts/host_report.py --fetch --collect` once, so the status file exists before the next nightly run.
- Open: the Pi isn't in `config/hosts.txt`.
- Found in review: a host that is down on the first run but has a saved report was called "never reported"; its report's time is now taken over.
- Seen while testing: tc-vmh-02 answers again and is 154 commits behind main.
