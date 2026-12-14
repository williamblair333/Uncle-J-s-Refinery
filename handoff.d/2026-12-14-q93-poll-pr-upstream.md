## 2026-12-14 — q93

- Found while reworking f6 run 2. auto-maintain refuses PROJ_ROOT == clone, so agent needs two checkouts: a runner
  and a work clone. stage1-exit-sudo-5.sh (in the QF drop, not in this repo) builds them.
- Red without the change: 5 of the new cases. The no-upstream case and the already-dirty-lock case pass on the old
  code by design (they pin "only when"). The held-lock case is a regression guard; the guard existed already.
- agent-runner-update.sh: the cron line ignores its exit code on purpose, so maintenance runs on the old code; the Telegram alert is what makes a stale runner visible.
- Codex review (12-14): a staged uv.lock change with the work tree at HEAD read as clean; a failing git status read as clean in agent-runner-update. Both fixed with red tests.
