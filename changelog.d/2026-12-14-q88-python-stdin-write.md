## 2026-12-14 — surface-write guard parses python fed on stdin and follows variable targets (QF q88)

- `python3 - <<'PY'` (and `-I -S -`, no-dash, path-qualified interpreters) runs its heredoc as code: the guard
  now parses that body like `python3 -c` and denies a surface write (`python_heredoc_status`). A python that
  runs a script file reads the heredoc as data and is skipped.
- The AST pass resolves names bound once to a literal path (str, `Path("…")`, `/` joins). A write whose target
  can't be resolved fails closed when the program names a surface-looking path.
- Test modules (`tests/test_*.py`) stay exempt, as before.
