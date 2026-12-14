## 2026-12-14 — Default Codex installer home

- `just codex-install` and `just codex-install --uninstall` default to
  `$HOME/.codex` when `CODEX_HOME` is unset or empty and print the directory
  used once. An explicit `CODEX_HOME` is preserved.
