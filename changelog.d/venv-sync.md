## 2026-12-25

- New nightly job `uncle-j-venv-sync` (00:20, `scripts/venv_sync.py`): it installs the merged `uv.lock` on this machine. When something changed it rebuilds the code index in full and runs the recall bench. If a new version doesn't start, the job puts the earlier one back and sends a Telegram message. It also sends one when the bench is below its limit. Re-run `./install.sh` to register the job.
