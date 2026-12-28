## 2026-12-28

- qfwatch: the worker's `watch_pattern` is now `qfagent/watch`, where its PR watch scripts live.
  The old value, `scratchpad/watch`, missed them, so the automatic handoff would have said that
  no PR watcher was running while one was.
- qfwatch: a restart runs tmux with the target's own PATH. tmux ignores `-e PATH=` for a new
  window and uses its client's, so the replacement window could say "claude: command not found"
  and every restart failed.
