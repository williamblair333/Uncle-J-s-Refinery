## 2026-12-28: qfwatch looks for the worker's PR watchers in its state folder

- `watch_pattern` in `config/qfwatch.json` must match the path of the worker's watch scripts. If
  they move out of `~/state/qfagent`, change it too, or the automatic handoff leaves them out.
- A `PATH` in a target's `window_env` is the PATH qfwatch runs tmux with, so it must hold both
  `tmux` and `claude`. The other `window_env` values reach the window through tmux's `-e`.
