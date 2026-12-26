## 2026-12-26

- The Langfuse SDK is now in `uv.lock`, in the optional group `tracing`. `install-langfuse.sh` installs the locked version; it used to take the newest one each time, which left three packages in the venv at versions that others there don't accept.
- `scripts/venv_sync.py` and `scripts/lock_drift.py` include that group wherever the SDK is installed. A host without tracing doesn't get it.
- By hand: `uv sync --inexact --frozen --group tracing`.
