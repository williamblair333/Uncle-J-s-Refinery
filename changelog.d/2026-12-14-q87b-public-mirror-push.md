## 2026-12-14 — public mirror: only main and tags (QF q87 part 2)

- `scripts/public_mirror_push.sh` pushes Gitea's main and tags to the `github` remote over the host's ssh key,
  fast-forward only (no force, no deletes, no other branch); a diverged GitHub main is refused with an alert.
  Run by the post-merge hook (background, timeout) and a daily cron (`--install-cron`); `--check` is a dry run.
- The drift check reads public addresses from `config/qf-public-mirrors.txt` directly, so stray GitHub heads
  are still found once Gitea's push mirror is gone.
- RUNBOOKS "Public mirror push": install, verify, the cutover steps, undo (re-add the Gitea push mirror).
- r2 (manager): push over HTTPS with gh as a per-command credential helper (the host ssh key is refused by
  GitHub); `--check` proves push rights via `gh api …/permissions.push`. Live --check: push rights yes.
