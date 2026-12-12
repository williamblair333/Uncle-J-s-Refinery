## 2026-12-12 — push gate delete path: network timeouts (f24 follow-up)

- `scripts/preflight_push_tests.py`: the delete path's `git fetch` and `git ls-remote` now get 30 s and 20 s. They
  shared the 5 s timeout meant for local calls, and a real fetch from Gitea takes about 10 s, so the first live
  sweep was refused (failed closed). Local calls keep 5 s.
