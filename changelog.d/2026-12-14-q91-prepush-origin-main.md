## 2026-12-14 — pre-push hook: a commit already on origin/main needs no re-test (QF q91)

- `scripts/git_prepush_tests.py` treats commits reachable from `refs/remotes/origin/main` as already tested,
  alongside the pushed-to remote's own tracking refs. A push to a bare URL (`public_mirror_push.sh` to GitHub)
  matched no tracking ref, so main's merged head ran the full preflight and hit its time limit (12-14 13:07).
  New commits still run the tests.
