## 2026-12-14 — Agent room and parity kit in git

- Code is now `features/agent-room/`; data stays in `state/agent-chat/`. The old copies of
  chat.py, heretic_bridge.py and parity/*.py in `state/agent-chat/` are left in place so
  running listeners and the bridge keep working; switch them to `just room` /
  `features/agent-room/heretic_bridge.py` at their next restart, then delete the old copies.
- `docs/STAND-INS.md` is the human guide. Heretic's parity row is still the 12-08 FAIL;
  rerun only with ~19 GB RAM free and swap not full (the 12-14 attempt froze the host).
- Open: SCORING.md readable by stand-ins.
