## 2026-12-28

- `scripts/memweave/sync_memory.sh`: on an account with neither the memweave venv nor a memory
  store, it prints one "not installed" line and exits 0. A store without a venv is still an error.
