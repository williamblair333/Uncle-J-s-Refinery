## 2026-12-28: qfwatch can restart the worker session, not only the manager

- `bash scripts/qfwatch/qfwatch.sh --target worker --window` opens the watcher in its own window
  of the worker's tmux session; it must be started whenever a worker session is started, the
  same way William starts `qfwatch` for the manager.
- A watched session is one whose environment sets `QFWATCH_TARGET`. Without it, the 70% text and
  the PreCompact hook behave exactly as before, so bill's sessions are unchanged.
- The context percentage hook must be wired in the watched account
  (`scripts/context_pct/install_settings.py install`), or qfwatch cannot see the context level;
  it says so at startup and reports it as a fault.
