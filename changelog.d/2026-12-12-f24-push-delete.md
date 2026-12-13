## 2026-12-12 — push-runs-tests gate: deleting merged branches needs no tests (f24)

- `scripts/preflight_push_tests.py`: a literal delete-only push (`git push REMOTE --delete|-d BRANCH...` or
  `:BRANCH` refspecs, optionally after `cd DIR &&` or `git -C DIR`) passes without tests only when every branch's
  live tip (ls-remote) is merged into the remote's main. An unmerged or missing branch is refused, naming it. Any
  other command, or any shell syntax beyond that, takes the normal test path.
- Deleting main, master, trunk, production or the remote's default branch is always refused.
