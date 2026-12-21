## 2026-12-21 — Hook overhead: what's done and what's left

From two weeks of transcripts (2026-12-07 to 12-21). William approved the list on 12-21. Usage shares are estimates.

1. **Sessions ignore William mid-task:** the `answer-first` hook, this change. After merge, run `scripts/install-discipline-hooks.sh` on each host. It blocked sessions that had just replied (q163): fixed, see `changelog.d/2026-12-21-answer-first-race.md`.
2. **Sessions run too long:** 80% of usage came from steps with over 200,000 tokens loaded. Save a handoff and restart around there.
3. **Background notices wake long sessions:** 47% of usage. Let scripts do the watching.
4. **The self-check runs too often:** fixed in its own PR (`changelog.d/2026-12-21-self-check-once.md`): 42% fewer checks in replay, known-error turns caught 11 of 13 (was 10).
5. **The delegation block:** now a reminder, in its own PR.
6. **The file-write guard's false blocks:** fixed in its own PR (`changelog.d/2026-12-21-surface-guard-clearance.md`): it accepts pre-mortem clearance, and 203 of 344 replayed blocks go away.
7. **The code-search guard:** open. Allow small reads, block large ones.
8. **Unused skills and long rules:** open.
9. **With-and-without test of the whole stack:** open. Run after the quota resets on 2026-12-23.
