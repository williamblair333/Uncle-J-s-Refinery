## 2026-12-06 — worktree cleanup tool (A3)

- `just worktree-cleanup` previews; `just worktree-cleanup --apply` removes merged, clean worktrees. Not run with --apply yet: the manager decides when (other sessions may be using a worktree). Worktrees in use by a live process, or holding state/ logs, are kept. While another login user (agent) has processes, `--apply` must run as root. With sudo, git still runs as the repo owner.
