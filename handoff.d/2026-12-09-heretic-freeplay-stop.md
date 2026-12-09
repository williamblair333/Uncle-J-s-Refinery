## 2026-12-09 — the two Qwen4-swap side findings, resolved

- **freeplay restore vs `heretic down`:** fixed on our side. `scripts/heretic.sh down` stops instead of removing while `freeplay active`. Still open in freeplay itself (bill/freeplay, not ours to edit without a PR): `restore` can only `docker start`, so any compose container removed during a session can't come back. A fix there would record compose labels at stop time and recreate from them.
- **delegate_status "up" while stopped:** not a bug. It probes live; freeplay stopped Heretic between skillforge's status call and its ask_heretic call. The misleading part was ask_heretic's "start it" hint, now freeplay-aware.
- **DeepSeek V4.1 dropped** (William, 12-09): `dsv41-engram` + `dsv41-pack` (111 GB) are in trash-cli, along with Qwen3.6 and RVN. `trash-list` shows them; `trash-rm <path>` frees the space. Revisit with the 125B at 128 GB RAM.
