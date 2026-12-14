## 2026-12-14 — Agent room, parity kit and stand-in guide in git

- The agent room (`chat.py`, Heretic's bridge, `room.json`, `SETTLED.md`) and the stand-in
  parity kit moved from the gitignored `state/agent-chat/` into `features/agent-room/`.
  Live data (room history, cursors, logs, run logs) stays in `state/agent-chat/`
  (`AGENT_ROOM_DIR`, `PARITY_RUNS_DIR`).
- New recipes: `just room …`, `just parity …`.
- New guide: `docs/STAND-INS.md`, how a person sets up, checks and undoes each stand-in.
