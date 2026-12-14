## 2026-12-14 — doc_claims: one symlinked claim no longer drops every ignore

- `scripts/doc_claims.py` `ignored_paths`: when `git check-ignore --stdin` exits other than 0/1 (e.g. 128 "beyond a
  symbolic link" for a claim through a linked .venv), ask per claim; a claim that still errors stays a miss.
