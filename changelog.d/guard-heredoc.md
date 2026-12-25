## 2026-12-25: invention-guard tells a heredoc from other uses of <<

- **Fixed:** a `<<` that starts no heredoc (`<<<`, `1<<n`, inside quotes) no longer hides the lines after it. A heredoc that a shell reads, `$(...)` in an unquoted heredoc, `eval` and `function` bodies are checked too.
- **Fixed:** thousands of `cd` on one line no longer make the guard slow; it refuses a folder path over 4,096 characters.
- **Fixed:** `commit_doc_guard` no longer crashes, and blocks the commit, when a commit message mentions `<<`.
