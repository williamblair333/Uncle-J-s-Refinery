## 2026-12-29

- **Gitea's log files are rotated every night too.** `config/state-rotation.txt` lists the four its cron jobs write; one had grown to 3.8 MB. Three old copies of each are kept, compressed.
