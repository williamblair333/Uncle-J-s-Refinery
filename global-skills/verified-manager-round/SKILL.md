---
name: verified-manager-round
description: Run a manager round over worker sessions and delegate helpers (Codex, agy, Heretic). Check every claim yourself before you report it, and say who said what. Use it when you take over a manager session, review a worker PR, or report a merge or break-glass result.
disable-model-invocation: true
---

# Verified Manager Round

## When to use
- You take over a manager session from a handoff note.
- A worker session opens a PR that you have to review and merge.
- Helpers (Codex, agy, Heretic) are reviewing or triaging work, and their findings will go into a report to the user.
- A tool says it succeeded, but the outcome matters: a merge, a rule restore, or a background loop.

## Core rule
Never relay a claim you haven't checked as if you had. Every finding in a report is one of two kinds:
- **Seen by me**: I read it or ran it this session.
- **Reported by X**: a worker or helper said it, and I haven't checked it.

If a report you already sent mixes the two, send a short correction. Say which item was second-hand, and list what you did check.

## Steps

### 1. Takeover orientation
- Read the last handoff entry. Note its timestamp and any gap with nothing logged since.
- Restate each open clock or gate from live state, not from the note. For example: is a required check still set, what is the current merged-PR count, and what end condition is still unmet.
- Name the real bottleneck. For example: "merges, not time".
- Start the session-local watches (heartbeat plus a monitor on the log). Tell the user they die with the session.

### 2. Routine PR merge (e.g. nightly lockfile)
- Confirm CI is green and check what changed (the version bump).
- If the local checkout has an uncommitted copy of the same file, compare it byte for byte with the merged version. Discard it only if the two are identical.
- After the pull, confirm local main matches origin. Report the short hash.
- Leave PRs outside the current workstream alone. Ask the user about them in one line.

### 3. Review a worker PR yourself
- Read the diff.
- Run the test suite in a clean worktree. Report the pass count.
- Describe the behaviour change in plain terms: what it did before, what it does now, and which cases are unchanged.

### 4. Fan out to helpers, one question each
Give each helper a question that suits it:
- **Codex**: does the test set cover every failure case? Get it to list them.
- **agy**: adversarial. "Find a path where a failed lookup lets the gate pass."
- **Heretic** (local): triage open BACKLOG items against the log.

Then check each answer:
- Compare each verdict with your own reading. Say whether it agrees.
- Read the cited log lines yourself before ticking BACKLOG items.
- Record where a helper was wrong. For example, "it called q63 done; it isn't, so q63 stays open".
- Note what a helper couldn't do. For example, "Codex's jail can't create a worktree, so the test run was mine."

### 5. Background merge loops
- If a hook rejects the command that creates a loop script, the loop never started. Check that the script file exists before you report "running".
- Rewrite the command so the hook accepts it, then confirm the loop is running.

### 6. Break-glass and other "success" output
- Don't trust the summary line ("RESTORED OK"). Check the real outcome yourself: is the PR merged, and is the rule restored, with its update time?
- If the outcome doesn't match the summary, read the tool's own log or record. `tail -N` may have cut off the error line.
- Report what actually happened and the exact server response, e.g. `405 "Not all required status checks successful"`.
- Label a guessed cause as a hypothesis. Compare with earlier runs: "worked on 12-07, same repo".
- Freeze retries until the cause is known. Send the diagnosis to the worker: agy for vendor docs and source, Codex to review the fix.

### 7. Side findings
- Report state you found along the way, such as runners that have been stopped for days with no restart policy.
- Send each fix to the worker as a small PR, ordered after the current item.

## Report shape
- **Where things stand**: clocks and gates, merges with short hashes, worker queue order.
- **What each helper did**: each finding, checked against your own work.
- **Real problems found**: what failed, why it matters, the hypothesis, and who is diagnosing.
- **For you**: only items that need the user. If there are none, say "Nothing needs you."
- Park new-credential asks as optional ("Review later"). Don't push them on the user.
