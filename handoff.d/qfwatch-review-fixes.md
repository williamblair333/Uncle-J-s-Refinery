## 2026-12-28: qfwatch reads one session's sample, and leaves handoffs alone

- The samples directory holds every session of every project, so a watcher acting on the
  newest file there would restart the wrong session. qfwatch starts claude with
  `--session-id`, keeps the id in `session_id_file`, and reads that sample alone. A target
  with `sample_fallback` (the worker) may use the newest sample until it has started a session
  itself; the manager has no 80% trigger until then, only the restart word.
- Automatic handoffs go to `auto_handoff_path`. `review/quality-framework/MANAGER-HANDOFF.md`
  is gitignored, so overwriting it would lose work with no way back.
- The watcher finds a live session by a process named exactly `claude`, so a fake session in
  `tests/test_qfwatch.py` must be a file with that name.
