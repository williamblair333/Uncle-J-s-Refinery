## 2026-12-23: tidier file-name rules in the local-model tools

- `ask_local` and `ask_heretic(files=...)` use a fuller list of file names they refuse to read.
  Templates such as `prod.env.example` and ordinary files such as `token-budget.md` still work.
