---
name: manager-worker-item-triage
description: Manager session resumes, re-arms its watchers, triages the worker's reported items (fix with a pinning test, park as a requirement, or keep on the human), holds risky script revisions until a failure cause is known, self-checks its own claims against the log, and restates the one pending human command in full every turn.
disable-model-invocation: true
---

# Manager: triage worker items and keep the human's one ask visible

## When to use
- You're the manager session in a manager/worker setup, such as a staged quality-framework effort.
- The worker reports findings, questions or proposed fixes, and you must decide each one without escalating to the human.
- The human owes one privileged step (a sudo apply, for example), and other work is blocked behind it.

## Steps

### 1. Resume cleanly
- Re-arm the recurring watchers before anything else: the heartbeat, any daily usage check, and the waiter on the human's pending command.
- Read why the last human-run step failed from what's recorded: timing, which checks pass, and which remain. Say what's inferred ("most likely stopped at or before X") and what's unconfirmed.
- If the failing script didn't capture its own output, make the rerun copy it into the run log. The next failure should then explain itself without asking the human.

### 2. Check what the worker is actually doing
- Compare the worker's current task with the handoff queue. If it's working on something the handoff doesn't list, ask what it is and who assigned it.
- **Hold revisions of high-review-cost scripts until the cause is known.** Example: root scripts that need a fresh independent review each round. Redirect the worker to the next unblocked queue item.
- Once the cause is known, the next revision contains only that fix. Older leftover review items become separate follow-ups.
- If usage quota is high, tell the worker to hand drafting and tests to cheaper delegates.

### 3. Decide each reported item yourself
Sort every item into one bucket and give a one-line reason:
- **Fix now:** have the worker open a PR. Add a test that pins the fix, so it fails if someone reintroduces the bad state before its precondition exists. Turn down alternative fixes that blur two metrics together, such as counting ordinary CI runs as gate runs.
- **Park as a requirement:** no code consumes the thing yet, so there's nothing to fix. Record the rule for whoever builds the consumer, for example "look up the default branch via API; never assume `main`."
- **Stays with the human:** the item depends on the pending privileged step being proven.
- **Answer the worker's question with evidence.** Cite `file:line`. Example: a digest only counts calls from a gate step that the repo doesn't have, so adding the repo would produce a false zero. Have the PR state the exclusion is deliberate.
- Update the backlog for every item and tick the ones that are done.

### 4. Merge with verification
- Before merging, confirm what the PR promises. Example: the copied script is byte-identical to the template.
- If you use a break-glass merge, restore branch protection afterwards. Confirm the new main head contains the PR commit, and quote a 12-character prefix.

### 5. Self-check pass after each report
- Re-read your own claims against the log. Fix any overstatement in a short "One correction" message that cites the dated log entries, and say what still holds.
- If nothing's wrong, say "Checked: nothing to correct."

### 6. Keep the human's ask visible
- Every message to the human ends by restating the pending command in full: a numbered "#1 what it does" line and one command per code block.
- Include any timing constraint, such as "after 09:15, because the 08:45–09:15 slot is off limits and the apply takes up to 15 minutes."
- Never write "see above."
- Tell the human explicitly when the worker's items need nothing from them.
