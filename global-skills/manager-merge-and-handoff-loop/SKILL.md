---
name: manager-merge-and-handoff-loop
description: Manager-session loop for keeping open PRs moving and handing the user privileged steps one at a time. Covers telling infra CI failures from PR failures, merge order, background merge-on-green, verifying main against the server, and running user commands with their output logged and checked.
disable-model-invocation: true
---

# Manager merge-and-handoff loop

Use this when a manager session oversees a worker and a queue of PRs, and some steps need the user's privileges (sudo, SSH to other hosts). It runs on top of an armed heartbeat and log monitor. See the "Periodic heartbeat" playbook.

## When to use

- After a session restart, when you're re-arming watchers and clearing a PR backlog.
- When a PR's CI is red and you need to know whether the PR or the CI machine caused it.
- When the user has to run commands you can't run, and you need to confirm each one worked.

## 1. Arm the watchers first

1. Heartbeat cron at off-peak minutes (e.g. :07, :27, :47). Each run does five things:
   - idle check
   - worker check
   - open-PR list
   - Monitor re-arm
   - one line in LOG.md
2. A log Monitor that follows LOG.md plus the user's run/out logs. Confirm it works by checking that it picks up your own first LOG line.
3. Confirm the worker session names you as its manager and checks in on its own schedule.
4. Tell the user these watchers live only in this session. They stop if it exits.

## 2. Triage red CI before touching the PR

- Read the failing step's log. A message like `Could not resolve host` or a failed dependency download means infra (the runner's network), not the PR.
- For an infra failure, re-run CI. Don't change the PR's code.
- If the same infra error comes back, the runner's network is the next thing to fix. Say so.

## 3. Merge order

1. Merge small, green, low-risk PRs first, such as a nightly lock-file bump. Read the lock diff and confirm it's only patch bumps.
2. Then refresh the red PR onto the new main by merging origin/main into the branch and pushing. This both fixes conflicts and triggers a fresh CI run.
3. Start a background merge loop that waits for green CI, then merges through the approved merge script, never the GitHub mirror. Log that the loop started.

## 4. Verify each merge

- Fast-forward local main and confirm it matches the server (`git ls-remote`), not just `git pull` output.
- Check the merge commit for the expected stamp (e.g. `Merged-by: gitea_pr.py`). Note the first live pass of any new check.
- Before overwriting a dirty local file on main (e.g. `uv.lock`), look at it. It's often the same nightly change that just merged.
- Afterward:
  - confirm no PRs are left open
  - tick the related task
  - remove your temporary worktree

## 5. Hand privileged steps to the user one at a time

- Number each step (`#1`, `#2a`...) and put one full command per code block, restated inline every time.
- Run it through `scripts/watched-run.sh` in the stack checkout. It keeps the output and exit code, so nobody pastes anything, and gives the command a real terminal. Write the absolute path, because the user may be in any folder:
  ```
  bash <stack checkout>/scripts/watched-run.sh run <TAG> <command>
  ```
- Before you hand it over, start `bash scripts/watched-run.sh wait <TAG>` as a background command. It prints the end of the log and `rc=N` when the run ends (exit 124: no result within two hours, start it again). After a restart, add `--last` to read a result that is already there.
- Put more than one command in a script: `run <TAG> bash ~/<script>`. The log keeps everything printed, so don't use it for commands that print secrets.
- State your assumptions in the command (checkout path, passwordless SSH). Say the log will show it if either is wrong.
- Ask the user to say "done". Send the next step only after verifying this one.
- For multi-host installs, send one host at a time and verify each one (e.g. the report reached the status page) before the next.

## 6. Verify the user's step yourself

- While it runs, follow the log (`~/.local/state/watched-run/<TAG>.log`). Report progress such as "50 marked for removal, 56 kept". Confirm it spares live work, such as the worker's in-use worktree.
- When it finishes, check four things:
  - the rc line is 0
  - there are no errors in the log
  - protected items survived (e.g. a git stash, which is repo-wide and not tied to a worktree)
  - ownership is intact (e.g. files under `.git` are still owned by the user)
- Log lines the Monitor surfaces that are your own entries: say "nothing new" in one line and keep waiting.

## 7. Status reports

Keep them short and use these sections:
- **Watching:** heartbeat, monitor, worker state
- **Done since last report:** merges with commit hashes, each verified against the server
- **Your open items:** numbered commands
- **Optional/deferred:** listed separately, not pushed on the user
