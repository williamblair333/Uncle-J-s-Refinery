## 2026-12-10 — break-glass: refuse up front when a Required Scoped Workflow blocks (AT7 on route A2)

- **Found by AT7:** with the canary's gate runner down, `break_glass.py` relaxed the rule and still got 405 "Not all required status checks successful". Gitea enforces a Required Scoped Workflow outside branch protection (`services/pull/commit_status.go`, `IsPullCommitStatusPass` → `EffectiveRequiredContexts`).
- **Now:** known Required scoped globs (`--scoped-required owner=glob`, or `QF_SCOPED_REQUIRED`, the audit's form) are checked before any write: no status, or any not-green status, refuses with the options (owner unticks Required, or William's delete-rule route via gate_bootstrap). Unknown scoped-looking contexts only warn. Status checks follow Gitea: glob match with `{a,b}`, `warning` fails, `skipped` passes, `(workflow_dispatch)` statuses ignored, every page read. A 405 after the relax names the likely cause. A status read failure blocks only when a required check depends on it.
- BREAK-GLASS.md and PLAN.md record route A2's drawback. Codex 2 rounds, agy 2 questions.
- Route B with its runner down: AT7-B (pending).
