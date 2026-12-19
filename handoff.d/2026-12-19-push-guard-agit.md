## 2026-12-19 — push-guard AGit fix needs a stack bump to reach agent sessions

- Agent sessions run the guard through `~/.claude/hooks/discipline/push-guard.sh`, a symlink into the pinned stack
  checkout (X1: `/home/agent/x1/stack`, pinned at a1e10a9). The fix reaches them only after the STACK_SHA bump.
- Until then an agent's `git push origin HEAD:refs/for/main …` is still blocked; William runs it with `!`.
