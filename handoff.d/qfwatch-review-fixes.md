## 2026-12-28: qfwatch reads one session's sample, and leaves handoffs alone

- The samples directory holds every session of every project, so a watcher acting on the
  newest file there would restart the wrong session. qfwatch starts claude with
  `--session-id`, reads the id back from the running process, and uses that sample alone. A
  target with `sample_fallback` (the worker) may use the newest sample written since a
  hand-started session began; the manager has no 80% trigger until then, only the restart word.
- Automatic handoffs go to `auto_handoff_path`. `review/quality-framework/MANAGER-HANDOFF.md`
  is gitignored, so overwriting it would lose work with no way back.
- The watcher scans every process for its parent, but reads command lines only under its own
  window: dma64 has about 5,000 processes, and reading them all took 0.25 s a check.
- The watcher finds a live session by a process named exactly `claude`, so a fake session in
  `tests/test_qfwatch.py` must be a file with that name.
- The full suite needs `.venv` in the worktree it runs in: without it, three tests in
  `tests/test_offline_smoke.py` fail for that reason alone.
