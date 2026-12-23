---
name: new-tool-build-pipeline
description: End-to-end pipeline for building a new standalone tool. Covers an alternatives scan, product brief and expert bar before any code, then delegated spec-only tests, regression tests for every bug found, a clean-machine gate, PR and CI watch, and an independent review triaged into fix-now versus known limits.
disable-model-invocation: true
---

# New Tool Build Pipeline

## When to use
- The user asks for something that might become a new tool, script or repo, for example "can something free my GPU/RAM before I game?"
- You've confirmed nothing on the machine already does it, and building is on the table.
- Don't use it for small edits to an existing tool. Use the normal PR flow for those.

## Step 0: Answer the question before offering to build
1. Check what exists locally, such as `just --list` and existing recipes. Say plainly whether anything does the whole job.
2. Name the closest ready-made tool and why it falls short, for example "raises clocks but frees no memory".
3. Measure the current state and show it as a table: what is using each resource (GPU memory, RAM, CPU), with real numbers.
4. Propose the command's shape: what it stops, what it pauses, what it deliberately leaves alone and why, and what the `off`/restore step guarantees.
5. Give the manual stopgap the user can run now, plus any side effects. For example, stopping a service also takes away the things that depend on it.
6. Ask before building, unless the goal is already agreed.

## Step 1: Professional bar before code
1. **Alternatives scan.** Find existing tools that do part of the job. Read their READMEs before deciding to build. Record the report.
2. **Product brief.** State scope, commands, the restore guarantees and non-goals. Include install steps; the clean-machine gate uses them later.
3. **Expert bar.** Write the standards list, such as a STANDARDS.md, that the result must meet. You'll check it with evidence at the end.

## Step 2: Implement, with tests written independently
1. Pick the delegate in the user's configured order. If one is out of quota, say so, give the reset date, and fall back to the next one. That's a quota limit, not a wrapper bug.
2. Write the implementation yourself. **In parallel, have the delegate write the tests from the spec alone**, without seeing your code.
3. Run the tests yourself. A delegate's "done" isn't evidence.
4. **Read the delegated tests against the spec** before trusting a pass.
5. Every real bug the tests catch gets fixed. Example: argparse subcommand defaults overwrote options given before the command.

## Step 3: Every bug gets a regression test
- For each bug found by tests, lint or manual checks, add a test.
- Prove the test **fails without the fix and passes with it**, then report the new pass count.
- Run lint as well. It catches real bugs too, such as picker keys that would crash on first use.
- Verify assumptions against live state. Example: a timer that's in `failed` state isn't `active`, so discovery must not re-enable it on restore.

## Step 4: Package and gate
1. Add the README, justfile recipes (thin, logic stays in scripts), licence and CHANGELOG.
2. **Dry run on the real machine.** Check the order (heaviest first, databases last) and check that protected items are left alone.
3. Create the repo, private if appropriate. If a push guard blocks pushing to main, even for a brand-new repo, go through a branch and PR on top of the server's initial commit.
4. **Clean-machine gate.** In the background, install the tool on a bare container (for example Debian) using only the brief's steps.

## Step 5: Integrate with the host project
- Find the single choke point every caller goes through (for example `scripts/heretic.sh up`). Add the guard there: refuse during a session, pass without one, allow an override.
- Have a delegate write tests for the guard, then run them yourself.
- Open the PR and watch CI. Report progress as "N of M checks done".

## Step 6: Use the CI wait
- Update STANDARDS.md with evidence per item. Report it as "X of Y done with evidence, Z partial, W open".
- Save memory notes for durable facts.
- Get an **independent review** of the code against the design from a different model.

## Step 7: Triage the review
Sort the findings into two lists:
- **Fix now**: each item is small and each gets a test. Typical classes:
  - races between restore and an in-flight stop or start
  - "before" state assumed instead of measured just before acting
  - journal missing runtime or boot identity
  - writes that aren't crash-atomic
  - unsaved flags
  - tracebacks on damaged input
  - parsing edge cases (multi-GPU, `[N/A]`, double spaces)
  - tiny terminals
  - flags read as commands
- **Document as known limits**: rare races outside the tool's control.

Then hand the fixes out, run the tests yourself and re-check CI. Merge only when every check passes.

## Reporting rules
- Report tool output faithfully: real counts, real failures.
- After each self-check, say "Checked: nothing to correct" or state the correction.
- End with what's waiting on the user. Examples are merging, a deploy that needs their action, or "nothing waiting on you".
