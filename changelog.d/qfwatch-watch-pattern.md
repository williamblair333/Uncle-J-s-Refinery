## 2026-12-28

- qfwatch: the worker's `watch_pattern` is now `qfagent/watch`, where its PR watch scripts live.
  The old value, `scratchpad/watch`, missed them, so the automatic handoff would have said that
  no PR watcher was running while one was.
