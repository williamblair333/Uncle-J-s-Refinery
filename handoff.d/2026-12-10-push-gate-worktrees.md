## 2026-12-10 — push gate ignores worktrees outside the repo

- **Open (next):** the `push-runs-tests` gate (`.claude/preflight.toml`, `scripts/preflight_gate.py`) always runs its check in the session's own cwd. A `cd <worktree> && git push` is allowed as a prefix but not followed, so a worktree outside the repo (e.g. `/opt/proj/wt-*`) is never what gets checked: the gate tested the main checkout (14 files, other sessions' dirty work) and timed out. Workaround used for #620: move the worktree under `.claude/worktrees/` (gitignored), so the session's cwd moves into it. Fix: follow a literal `cd` prefix, or refuse with "put worktrees under .claude/worktrees/".
- **Done:** #620 merged (`e130764c40e1`), research-later entries only.
