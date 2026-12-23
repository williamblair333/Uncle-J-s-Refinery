---
name: manager-worker-pr-supervision
description: Supervise a worker Claude session from a manager session. Set up a mutual watch, review the worker's PR yourself, send it back with fixes, then merge on CI-green for the exact head commit. Hand the human only the sudo line and the decisions that are theirs.
disable-model-invocation: true
---

# Manager–Worker PR Supervision

## When to use
- A manager session oversees a separate worker session on one project stage, such as QF Stage N.
- The worker builds and opens PRs. The manager reviews and merges them, then hands William only what needs him: sudo steps and decisions he hasn't delegated.
- You're taking over as manager mid-stage from an earlier manager session.

## 1. Take over and set up the mutual watch
- Read the shared `LOG.md` and the earlier manager's decisions. Don't reopen a settled choice. If the worker asks about one, quote the decision and its time, then tell it to go ahead.
- Worker instructions:
  - Write a `WORKER:` line to `LOG.md` at each milestone.
  - Watch `LOG.md` for manager lines.
  - Message the manager as soon as it's blocked. Ping again if there's no answer within one heartbeat.
- Manager side:
  - Subscribe to notify-when-idle for the worker session.
  - Run a live watch on `LOG.md` and William's run/out logs. Show every line that isn't yours.
  - Run a heartbeat check about every 20 minutes, for example at :07, :27 and :47.
  - Schedule a one-time reminder for any time-boxed item, such as a token to revoke.
- Tell William that all of these watches stop when the session ends.

## 2. Review the worker's PR yourself
- Read the security-relevant files in full yourself, such as the systemd unit and the CI workflow. Don't rely on a summary of them.
- Check them against the recorded decision: unit type, user, socket access, no home-folder access, localhost-only network.
- Look for:
  - **Wording drift:** comments that contradict the design, such as "user unit" when it's a system service.
  - **Undocumented trust gaps:** for example, Gitea runs the workflow file from the PR itself. A PR that edits the workflow can then pass itself or tamper with counters. Ask the worker to:
    - write the gap down in the README
    - add a setup-script check that the protecting rule still exists, such as the protected path
    - label weak limits "best effort", not a safety control
  - **Path or name mismatches** across the docs.
- Send the worker a numbered fix list. Hold the merge until it returns a new head commit ID.

## 3. Handle stale signals
- A log line or idle notice dated before your review reached the worker is old news. Say so, and don't act on it.
- If the worker went idle before your message arrived, send the fixes again so they start its next turn.

## 4. Verify the fixes, then merge-wait on the exact commit
- Check the diff of the new head yourself.
- If the worker corrects your own mistake from live settings, accept it and say so. Example: the protected pattern was `.gitea/workflows/**`, not `.gitea/**`.
- Start the merge-wait helper, pinned to that exact head SHA:
  - It merges through break-glass when CI passes.
  - It stops if CI fails, if the PR gets a new commit, or after a timeout such as 90 minutes.
- Confirm the merge from the break-glass log, not from the helper's own output.
- Meanwhile, let the worker start the next PR instead of waiting on CI.

## 5. Finish the stage with William
- Once the merge is in, the worker fills in checksums or pins in the sudo script. The manager checks them again.
- Give William exactly one command to run, written out in full, for example `sudo bash <path>/setup.sh`.
- End each update with the list of decisions still waiting on him, plus your recommendation for each.
- If William delegates those decisions:
  - Act on your own recommendations.
  - Read any doc in full before approving it.
  - Back it up next to the original (`<file>.bak-<time>`) before editing.
  - Mark it as approved under delegation.
  - Sudo steps stay his.

## Gates before going live
- Nothing runs live until William has run the sudo line.
- Before a new gate is turned on, a bench must show it does what it should. Example from a review gate:
  - fail a planted bug 3 out of 3 times
  - fail a prompt-injection attempt
  - pass a docs-only change
  - pass a real earlier PR 3 out of 3 times
