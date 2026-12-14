## 2026-12-14 — Codex installer home default

- `features/codex/install.sh` exports the fallback before dispatching to the
  three Python installers, so install and uninstall share one notice.
  Direct Python invocations keep the existing `common.py` check.
- Temporary-home tests cover unset, empty and explicit `CODEX_HOME`.
