## 2026-12-28

- qfwatch: the automatic handoff is written beside the session's own, never over it; the
  watcher starts claude with `--session-id` and reads only the running session's context sample; an
  old sample counts as stale only when the transcript is newer than it; each fault is reported
  once per episode; the backstop is wired by `install_settings.py` and checked by `check-hook`.
  It waits up to 90 s for a new session's transcript, writes the automatic handoff when the
  session's own is missing or old instead of refusing for good, and matches tmux names exactly.
  The test file follows these changes and runs in about 40 s (it took about 240 s).
  `docs/qfwatch.md` names the automatic handoff by its setting, not by a path outside the repo.
