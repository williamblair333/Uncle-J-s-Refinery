---
name: manager-session-ops
description: Run a manager session that supervises a worker, keeps PRs moving and hands the user privileged commands one at a time with logged output and verification. Covers heartbeat and log-monitor arming, telling a CI infra failure apart from a PR failure, and the serialized merge loop.
---

# Manager Session Ops

## When to use
- You're the manager session over a worker session. Examples are the QF manager and a worker such as `autark-*`.
- PRs are queued and some have red CI.
- The user has to run commands you can't run, such as sudo or SSH to other hosts, and you need proof they worked.

## 1. Arm the watchers (start of session, or after a restart)
1. **Heartbeat cron**, every 20 minutes, offset from :00 (for example :07, :27, :47). Each run does five things:
   - runs the idle-check script
   - checks the worker
   - lists open PRs
   - re-arms the Monitor
   - appends one line to `LOG.md`
2. **Log Monitor** follows `LOG.md`, `william-run.log` and `william-out.log`. It expires after about 30 minutes, and the heartbeat re-arms it.
3. **Confirm the worker**:
   - Ask the worker to confirm you're its manager.
   - Confirm its check-in interval.
   - Confirm its current item.
4. **Tell the user the limits.** The cron lives only in this session, so it stops when the session exits.
5. **Ignore your own echoes.** When the Monitor fires on a LOG line you wrote, say "nothing new" and keep waiting.

## 2. Triage a red CI run: infra or PR?
1. Read the failing step's error first.
   - Network errors such as `Could not resolve host` while fetching a dependency are runner or infra problems.
   - Those aren't the PR's fault.
2. For an infra failure, don't touch the PR's code. Refresh the branch onto current main instead. That gives a fresh CI run.
3. If the same infra error comes back, the runner's network is the next thing to fix. Log it as its own item.
4. When the fresh run is green, report it as confirmation that the earlier failure was infra.

## 3. Serialized merge loop
1. Order the queue.
   - Merge small green PRs first, such as nightly lock-file bumps after you've checked the lock diff.
   - Then refresh the remaining PRs onto the new main.
2. For each PR, run a background job that waits for green CI and then merges.
3. After each merge, verify all of these:
   - **Local main matches the server.** Check with `git ls-remote`; don't trust the pull output.
   - **The merge stamp is present**, for example `Merged-by: gitea_pr.py` in the merge commit.
   - **The open-PR list** is current.
4. Tick the item in the task list or BACKLOG.
5. Remove your temporary worktree.
6. Log a timestamped line to `LOG.md`.

## 4. Hand the user privileged commands, one at a time
1. Group what's left:
   - **Required items** go to the user.
   - **Optional or deferred items** are mentioned in one line only.
2. Send **one numbered command per message**, formatted like this:
   - `#N what it does`, then a short plain-language explanation.
   - A single code block.
   - Restate the full command; never "see above".
3. Every command goes through `scripts/watched-run.sh` in the stack checkout, which keeps its output and exit code and gives it a real terminal:
   ```
   bash <stack checkout>/scripts/watched-run.sh run TAG <cmd>
   ```
   - Write the absolute path.
   - Before you hand it over, start `bash scripts/watched-run.sh wait TAG` as a background command. It prints the end of the log and `rc=N` when the run ends. After a restart, add `--last`.
   - Don't use it for commands that print secrets.
   - A script that already writes to `william-run.log` can keep doing so; the log Monitor covers it.
4. State your assumptions up front, such as the checkout path on a remote host or passwordless SSH. Say that the log will show it if they're wrong.
5. Ask the user to say "done". Meanwhile, watch `~/.local/state/watched-run/TAG.log` live and narrate progress briefly, for example "50 marked for removal, 56 kept".
6. After it finishes, verify from the log and the live system before sending the next command:
   - rc=0 and no errors.
   - Things that should survive did survive. Examples: the worker's live worktree, a repo-wide git stash, file ownership under `.git` after sudo.
   - Its effect reached the target, such as the report arriving at the status endpoint.
7. For multi-host installs, send one host at a time and verify each before the next.

## 5. Guard collisions
If a write guard hook blocks an append because the text names script paths, use the Edit tool for that file. Don't use a shell redirect, and don't try to bypass the guard.

## Status report shape
- **Watching:** the heartbeat, the monitor and the worker, with the next fire time.
- **Done since last report:** each item gets one line of evidence, such as a commit SHA that matches the server or a stamp that's present.
- **Your open items:** numbered, with the full command inline.
