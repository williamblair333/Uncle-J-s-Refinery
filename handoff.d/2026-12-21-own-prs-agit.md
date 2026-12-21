## 2026-12-21 — Opening PRs from dma64

- Since 2026-12-19, sessions running as `bill` on dma64 lack Gitea write access. Commit in a worktree and run `python3 $STACK_ROOT/scripts/agit_handoff.py --title T --body-file F --from <session>` there. Add `--update <N>` for an open PR.
- The agent opens the PR and the QF manager relays its number.
- The `agent` account on dma64 still pushes directly; only `bill` hands over.
