## 2026-12-09 — Heretic and freeplay: down keeps the container, ask_heretic names the game session

- **Fixed:** `just heretic down` during an open freeplay session now runs `docker compose stop` and keeps the container, so `freeplay restore` can start it again. Before, `down` removed the container and restore failed with "No such container: llama-heretic". `FREEPLAY_IGNORE=1` still removes it.
- **Fixed:** when Heretic is unreachable because a freeplay session is open, `ask_heretic`'s hint says so and points to agy. Before, it said to start Heretic from the chat page, which `heretic.sh` refuses during a game.
- **Not a bug:** `delegate_status` saying Heretic was "up" minutes before a refused call. It probes `/v1/models` live on each call; the freeplay session stopped Heretic between the two calls.
