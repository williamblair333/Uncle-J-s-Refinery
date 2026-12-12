## 2026-12-12 — commit_doc_guard fails closed for commits (q68)

- `scripts/commit_doc_guard.py`: an internal error (e.g. a git timeout in the fragment check) used to allow the
  commit unchecked. For a `git commit` command it now denies with the error type and says to retry;
  `COMMIT_DOC_GUARD_FAIL_OPEN=1` allows it when the guard itself is broken. Other commands stay allowed on an error.
