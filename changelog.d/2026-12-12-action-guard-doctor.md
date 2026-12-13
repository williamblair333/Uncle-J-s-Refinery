## 2026-12-12 — Install and repair action-guard

`./install.sh` now installs action-guard. If the symlink or PreToolUse entry goes missing,
`just doctor` reports a migration. Run `just doctor --fix --check action-guard` and restart Claude Code.
- Run from a linked worktree, both guard installers and the doctor refuse (`worktree` / INFO) instead of repointing the global hook into the worktree.
