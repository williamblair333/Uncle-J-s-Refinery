## 2026-12-28

- qfwatch: the automatic handoff is written beside the session's own, never over it; the
  watcher starts claude with `--session-id` and reads only that session's context sample; an
  old sample counts as stale only when the transcript is newer than it; each fault is reported
  once per episode; the backstop is wired by `install_settings.py` and checked by `check-hook`.
  The test file follows these changes and runs in under 40 s (it took about 240 s).
