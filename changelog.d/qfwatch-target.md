## 2026-12-28

- `scripts/qfwatch/`: one watcher that replaces a long-running Claude session before its context
  fills, for the QF manager (as before) or, with `--target worker`, for the worker. Signals: the
  session's own `restart` word at 70%, and a context sample at 80% where the watcher writes the
  handoff itself. A PreCompact backstop holds off automatic compaction while the restart runs.
  Every session's facts are in `config/qfwatch.json`; `docs/qfwatch.md` explains it.
