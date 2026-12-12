## 2026-12-12 — invention guard covers anatomy-lab worktrees named al-*

- `config/invention-roots.txt`: one more root for anatomy-lab worktrees named `al-*` (the QF naming), next to
  `anatomy-lab*`. Before this, an `inventions/` folder in an `al-*` worktree matched no root and no R3/R4
  pattern, so every session could read it.
- Deliberately not a `worktrees/*` root. R5's ancestor match is by name only, so that would deny the Grep tool,
  `grep -r`, `rg` and `index_folder` inside every worktree of every repo. An `al-*` worktree now carries the same
  R5 cost as the main anatomy-lab checkout.
- Tests: path checks and Bash `cat` deny `al-*` invention paths (absolute and relative). A non-inventions file in
  an `al-*` worktree is allowed. Other repos' worktrees stay searchable (regression guard). Two tests load the
  real roots file. Guard suites: 79 → 95 passed. Bench over 7 days: 14 denies before and after
  (R3 5, R5 9, out of ~18.8k calls).
