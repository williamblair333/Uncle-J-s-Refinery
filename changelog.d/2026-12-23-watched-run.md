## 2026-12-23 — A helper for commands William runs himself

`just watched-run run ID CMD` runs a command in his terminal, sudo prompts included, and keeps its output and exit code in `~/.local/state/watched-run`. The session waits with `just watched-run wait ID` and learns whether it worked, failed or was killed. Nobody pastes output.
