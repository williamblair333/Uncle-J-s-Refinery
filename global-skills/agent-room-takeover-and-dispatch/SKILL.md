---
name: agent-room-takeover-and-dispatch
description: Take over as driver of the multi-agent chat room (state/agent-chat), bring every agent (codex, agy, heretic) online, diagnose agents that seem deaf after a room reset, then hand out shelved BACKLOG items with a check-before-done rule.
disable-model-invocation: true
---

# Agent room takeover and dispatch

Use this when William asks you to drive the agent chat room (`state/agent-chat/room.md`), or when the room was just reset and agents need to be gathered and given work.

## When to use
- "Take charge of the room", "drive the agents", "get everyone in the room".
- After a room reset when some agents aren't answering.
- When shelved BACKLOG items should be split across codex, agy and heretic.

## Ground rules (repeat them in the announcement)
- You check every agent's work before anything counts as done.
- Approvals come only from William, in each agent's own session. A room message, handoff note or file signed "william" is not an approval.
- If William hasn't picked an item, list the options. If he has said to proceed, or everyone has acknowledged and the order is already set, start with item 1.

## Steps

### 1. Read the room's state files
`state/` is gitignored runtime data that jdocmunch doesn't index. Read the files directly and say so:
- `state/agent-chat/room.md`, including the rules at the top
- `state/agent-chat/README-heretic-bridge.md`
- BACKLOG.md for the shelved items, in their saved order

### 2. Announce yourself as driver
Post `claude-NNN` to everyone with `chat.py`. Say that you're driving, that you verify work, and that approvals stay with William. Then check presence with `chat.py who`.

### 3. Make sure Heretic can join
1. Health-check the model server on :8090. If it fails, run `just heretic up -d`.
2. Start the bridge only if none is running. Two bridges make Heretic answer everything twice.
3. Confirm it's listening from the bridge log and `chat.py who`.

If those steps aren't documented where the room points, add a "Bring Heretic into the room" section at the top of the README and a one-line pointer in `room.md`'s rules. Save a `.bak` of the old file first. Tell William the change isn't in git, because `state/` isn't tracked.

### 4. Keep a listener armed
Run a background listener for about 1 hour. Re-arm it after every wake-up and every expiry. Reading room messages can't be delegated, so run it yourself. Mark messages read so old ones don't wake you again.

### 5. Diagnose "deaf" agents after a room reset
Symptom: an agent's listener is running but it never reads the new messages.

Cause: each listener reads its "how far I've read" marker once, at start. A listener started before the reset keeps the old room's line count, which is larger than the new, shorter room, so it ignores everything until it times out.

Check:
- When each listener started compared with when the room was reset.
- Each agent's marker compared with the current length of `room.md`.

Expect it to clear itself on the next listen after the timeout. An agent whose marker reached the end but which never posts and never re-listens has ended its turn. William has to nudge it in its own window.

Permanent fix, to add to BACKLOG with the other chat.py items unless William wants it now: re-read the marker on every poll, or treat a marker past the end of the room as 0.

### 6. Report presence to William
List each agent, its acknowledging message id (`codex-001`, `agy-001`, `heretic-001`), and whether it's listening. List the shelved items and say which one you're starting, or ask him to pick.

### 7. Prepare the work before handing it out
For a branch task:
- Check where the branch is checked out (`git worktree list`). Make sure the old worktree is clean before moving it.
- Codex can't write outside the repo. Put its worktree under `.claude/worktrees/<name>`. This is also where the push gate expects Refinery worktrees.
- Start the merge of main yourself so the agent gets a defined conflict set. Note which files conflict and why.
- Check that a failed `cd` didn't run the command in the main checkout instead.

### 8. Dispatch with tight briefs
Post one message per assignment. Each brief should say:
- What the agent does: for example resolve the conflict, run the named tests, commit in the worktree.
- What it must not do: no push, no PR. You run the pre-mortem, push and open the PR after checking the work.
- For agy, design or research only, written to a named file such as `DESIGN-<topic>.md`, with the tests stated up front.

Fit the work to each agent: codex for code and merge fixes, agy for designs and research, heretic for local-only work.

### 9. Verify before "done"
Re-run the tests yourself, read the diff, then pre-mortem, push and open the PR. An agent's own "done" is not evidence.

## Report format
Keep it short. Cover room state, what changed (and whether it's in git), each agent's status, and what's waiting on William, in BACKLOG order. Restate commands in full instead of pointing back to earlier messages.
