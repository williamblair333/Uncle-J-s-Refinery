## 2026-12-12 — invention pre-push hook: no invention content while a push mirror exists

- `hooks/git/invention-prepush.py`: git pre-push hook that refuses a push carrying `inventions/` or an
  `invention: yes` SOURCE.md while `.quality/mirrors.txt` (the pushed commit's or the remote main's) lists a mirror.
  Fails closed; prints paths, never contents (QF f26, layer a).
- `scripts/invention_prepush_install.py check|install|uninstall <repo>...`: symlink in the common git dir, so
  worktrees share it; refuses to replace a foreign hook or work under `core.hooksPath`. Not installed by this change.
