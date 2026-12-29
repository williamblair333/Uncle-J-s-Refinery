## 2026-12-29: gitea's logs in the nightly rotation

- `config/state-rotation.txt` has four gitea log files, limit 1 MB. The first run rotates `win-runner-reaper.log`. gitea's `STANDARDS.md` (logs-bounded) points here.
