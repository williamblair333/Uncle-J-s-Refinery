## 2026-12-26: red/green rounds 5 and 6

- 5 skills that can fire have no case yet: writing-for-agents, manager-merge-and-handoff-loop, post-upgrade-mcp-integration, review-queue-triage, stack-not-at-head-remediation. The 51 others without one are switched off for the model.
- Read the answers before trusting the table: four of the eleven pass rules were wrong and were corrected after the run (see `_note` in cases.json).
- agy loads the user's global rules in both arms, so red means those rules without the skill. A run that fails with `agy_paced` only needs a retry a few minutes later.
