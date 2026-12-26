## 2026-12-25: nightly venv sync

- The nightly upgrade runs in the agent account and only changes `uv.lock`. `scripts/venv_sync.py` is the other half: it installs the merged lock on the machine that uses it.
- A night that fails leaves `state/venv-sync-pending.json`, and the next night finishes it. Log: `state/venv-sync.log`. Off switch: `uncle-j-venv-sync` in `state/disabled-features`.
- **Still open:** the cron line has to be registered once per machine after the merge. Windows has no such job yet (`scripts/win/schedule-tasks.ps1`).
- First real run, 2026-12-25: jcodemunch-mcp 1.108.544 to 1.108.560. Docs recall is 45 percent (57.5 on 2026-12-05, 47.5 on 2026-12-16), below the limit, so the slow fall is older than this update. Next: find its cause.
