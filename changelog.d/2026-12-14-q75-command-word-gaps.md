## 2026-12-14 — surface-write guard: command words behind wrappers and interpreters (q75)

- `hooks/pre-mortem-guard/write-targets.bash`: `normalize_write_command` strips time/busybox/xargs/env/sudo/nice/
  timeout/stdbuf and path prefixes, so `.venv/bin/python`, `busybox tee` and `xargs tee` get the bare command's verdict.
- `bash -c`/`sh -c`/`eval` bodies are scanned recursively (depth 2); `python -c` bodies are parsed with `ast` for literal
  `open(.., w/a/x)`, `write_text`, `write_bytes`, `symlink_to` targets. rsync and `<` are parsed; `{ ...; }` is entered.
- Opaque command words (`$C`, `$(...)`) deny only when the text names a surface path.
- A/B over 6335 real commands: 0 newly allowed, 2 newly denied (heredoc `.py` append then `.venv/bin/python`, which main
  already denied with `python3`).
