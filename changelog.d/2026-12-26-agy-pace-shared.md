## 2026-12-26

- `scripts/delegate/server.py`: agy's hourly limit is now counted in the main checkout's `state/agy-pace.json` when the server runs from a git worktree. Each worktree had its own count, so runs from one didn't use up the shared limit. A test loads the server from a real worktree and checks the path it uses.
