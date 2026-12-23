---
name: delegate-cross-check-round
description: Run one review round across several helper models (Codex, agy, Heretic), check each claim against your own evidence, and report who verified what. Also covers confirming that a "success" from a merge tool actually changed state.
disable-model-invocation: true
---

# Delegate Cross-Check Round

## When to use
- A manager or reviewer session is handling a PR or backlog, and several helpers (Codex, agy/Gemini, Heretic/local) can each take part of the checking.
- You're about to report results that mix your own verification with a helper's or worker's claims.
- A tool such as a break-glass merge reports success, and you need to confirm the change really happened.

## Core rule
A helper's "done" or "found nothing" is a pointer, not evidence. Before anything is ticked or merged, confirm it with your own read, test run, or log line. In the report, keep what you saw separate from what someone else told you.

## Steps

### 1. Split the round by what each helper is good at
Give each helper a bounded question with a check you can run on its answer:
- **Codex** reviews whether the tests cover every failure case. Example: list the error classes, such as 401, 403, 404, 500, a refused redirect, and a timeout, and ask whether each one has a test.
  - Codex's jail may not be able to create a git worktree or run pytest. If so, run the suite yourself.
- **agy** does an adversarial path search. Example: "Find any path where a failed lookup lets the gate pass." Compare its answer with your own reading of the diff.
- **Heretic** triages local or private material. Example: sort the open BACKLOG items against LOG.md and say which ones are done.

### 2. Do your own floor check
- Read the PR diff yourself.
- Run the test suite in a clean worktree and record the count, such as "52 pass".
- Read the exact LOG lines a helper points to.

### 3. Reconcile each helper's answer
For every claim, record one of three outcomes:
- **confirmed** means it matches your evidence, so act on it. Example: tick the BACKLOG items.
- **wrong** means your evidence contradicts it, so leave the item open and say so. Example: "Heretic called q63 done; it isn't, it stays open."
- **unverified** means it's only reported, such as a worker relaying "Codex found 2 issues, fixed". Label it as the reporter's claim.

### 4. Correct attribution right away
If a sent message presented someone else's report as your own finding, send a short correction. Name the claim you didn't see yourself, and list what you did verify.

### 5. Verify state after a "success" from a tool
After a merge tool prints something like `RESTORED OK`:
- Query the real target state, for example whether the PR is merged. Don't trust the summary line.
- If the state is wrong, don't rely on `tail -N` of the output, because it can cut off the error line. Read the tool's own log or record to find the actual error, such as an HTTP 405 "Not all required status checks successful".
- Check that the side effects were undone, such as the protection rule being restored, along with its timestamp.
- Mark any explanation for the failure as a hypothesis until it's confirmed. Freeze retries until the cause is known, and send diagnosis to the helpers: agy for vendor docs and source, Codex for the fix review.

### 6. Report
- Give per-helper lines: what each one did, and whether you confirmed it, found it wrong, or couldn't verify it.
- Say what merged, with the main commit hash compared against origin.
- List real findings and side findings, such as stopped runners with no restart policy, along with who owns the fix.
- End with "Nothing needs you", or with the specific asks that need the user.

## Anti-patterns
- Ticking a backlog item because a triage model said it was done.
- Presenting a worker-relayed review as if you had seen it.
- Accepting "OK" from a merge or restore script without checking the target state.
- Retrying a failed privileged action before the cause is known.
