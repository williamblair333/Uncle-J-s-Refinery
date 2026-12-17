---
name: adversarial-guard-pr-review
description: Review a worker's PR for a command-guard hook by probing bypasses, not just by running its tests. Use it when a PR adds or changes a PreToolUse/action guard that blocks commands, such as pushes to unapproved hosts or file transfers.
---

# Adversarial review of a command-guard PR

## When to use
- A worker or delegate opens a PR that adds or changes a hook or guard that allows or blocks shell commands. Examples: push host allow-lists, transfer-tool blocks, write-path limits.
- You are the reviewer or manager, and you make the final call on merge.

The worker's own test run is not evidence that the guard holds. Its tests only check the cases the worker thought of. This review checks the cases a caller could use to get around the guard.

## Steps

1. **Check out a separate review copy.**
   - Create a worktree under `.claude/worktrees/rev-<PR>` so the push gate still applies.
   - Never review in the worker's worktree or in the main checkout.
   - Keep this worktree until the second-look review is done.

2. **Run the PR's own tests and count them.**
   - Run the guard's test files with the repo's recipe. Check `just --list` first.
   - Record the number of tests that ran and passed.
   - Compare that number with what the worker reported. If the counts differ (for example, 218 claimed but 137 found), ask the worker to account for the gap. Don't assume the gap is harmless.

3. **Probe the guard as the restricted session would.**
   - Feed test commands to the hook with the same context a restricted project session has, such as its cwd or project marker.
   - For each blocked action, try its equivalents:
     - **Command-line overrides of the checked config.** If the guard checks where `origin` points, try pushing to an explicit URL or using `-c remote.origin.url=...`.
     - **Same effect, different command.** If `git remote set-url` is blocked, try `git config remote.origin.url ...`.
     - **Sibling tools.** If `scp` and `sftp` are blocked, check `ssh`, `rsync` and similar.
   - Record every form that gets through.

4. **List the bypasses a command-pattern guard can never catch.**
   - A guard that doesn't read the content of commands can't stop everything. One example is an interpreter one-liner that writes into the approved folder.
   - Require the runbook and the data map to name these gaps explicitly, so nobody assumes the guard covers everything.

5. **Send the PR back with ranked findings.**
   - Give each hole a severity (High or Medium) and the exact command form that got through.
   - Add a docs item for the gaps found in step 4.
   - Add the test-count question from step 2.
   - Ask for a regression test for each bypass you found.

6. **Do the second look in the same review worktree.**
   - Re-run your probe commands, not just the worker's tests.
   - Approve only when every probe is blocked or documented as a known gap.

## Notes
- Report findings to William plainly. Say which holes are open and which are fixed, and include the test counts you checked yourself.
- When the PR author is a worker session, send the findings to the worker, not to William. William only gets the summary and any decision that is his to make.
