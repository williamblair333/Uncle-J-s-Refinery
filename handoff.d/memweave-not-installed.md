## 2026-12-28: the worker account no longer reports a failed Stop hook every turn

- The `agent` account has no memweave, so `sync_memory.sh` exited 1 at every turn end. It now
  exits 0 when there is neither venv nor store. If the store exists and the venv is gone, it
  still exits 1: that index is going stale.
