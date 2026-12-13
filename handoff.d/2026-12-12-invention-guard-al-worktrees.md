## 2026-12-12 — invention guard: al-* worktrees

- anatomy-lab worktrees must be named `anatomy-lab*` or `al-*` to be guarded. A worktree with another name, or a
  clone outside /opt/proj, is unguarded. That goes on the same-uid residual list for William.
- Next (QF 3.5 item 5): the 9 deny probes, logged, including an `al-*` path that was allowed before this change and
  is denied after. Then the anatomy-lab data-map rule (break-glass).
- BACKLOG review-later `invention-guard-gitdir-roots`: a name-independent check based on the worktree's gitdir.
