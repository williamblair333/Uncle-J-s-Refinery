## 2026-12-06 — CI just check (A11)

- If CI now fails at "Verify just on PATH", the runner doesn't honour `$GITHUB_PATH` between steps; then prepend `$HOME/.local/bin` to PATH inside the pytest step instead.
