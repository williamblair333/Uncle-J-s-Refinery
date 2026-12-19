## 2026-12-19 — push-guard allows AGit PR pushes (refs/for/<branch>)

- `hooks/discipline/push-guard.sh` read `HEAD:refs/for/main` by its last component (`main`) and blocked every
  AGit PR push from agent sessions. A refspec destination under `refs/for/` now counts as a PR, not a push to main.
- The exemption is narrow: the destination only (`refs/for/main:refs/heads/main` still blocks), exact lower-case
  `refs/for/`, and only for a fully static word (`HEAD:refs/for/main$(x)` still blocks). Direct pushes to
  main/master/production, `HEAD:main`, `refs/heads/main` and bare `git push` on main are unchanged.
- Tests: `AGIT_ALLOW`, `AGIT_STILL_BLOCKED` and two more cases in `tests/test_push_guard.py`.
