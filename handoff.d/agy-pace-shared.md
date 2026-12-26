## 2026-12-26

- agy's pace file is shared by all worktrees. The spent-quota file (`state/agy-quota.json`) and the call log (`state/delegate.jsonl`) are still per worktree: tests that forget to point them elsewhere would write into the live ones, so check that first. The test loads the real server from a real worktree; undoing the lookup, its guard or the constant each fails it.
