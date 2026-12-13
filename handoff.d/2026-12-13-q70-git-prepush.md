## 2026-12-13 — q70: git pre-push hook for script pushes

- Live step after merge: run `./install.sh` (or the by-hand `ln -sT` in docs/RUNBOOKS.md) on each Refinery
  checkout; until then the hook isn't wired. Worktrees share the main checkout's hooks dir.
- The tests run on the working tree, as the Claude gate does; a dirty tracked tree is tested as-is (no stamp).
- Bypass: `git push --no-verify` (a git hook can't stop that).
