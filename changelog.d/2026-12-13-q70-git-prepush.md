## 2026-12-13 — git pre-push hook runs the push tests (q70)

- Added `scripts/git_prepush_tests.py`, a git pre-push hook. It runs `scripts/preflight_push_tests.py` for pushes
  made from scripts, which the Claude PreToolUse gate never sees. Deletions and commits the remote already has
  need no tests; any other pushed commit must be the checked-out HEAD.
- `install.sh` links it as the repo's pre-push hook, keeping any different existing hook with a warning.
- `scripts/preflight_push_tests.py` records any passing run on a clean HEAD (not only `--full`), so the hook's
  second run for the same push ends at once.
- Runbook: docs/RUNBOOKS.md "Git pre-push hook for push tests".
