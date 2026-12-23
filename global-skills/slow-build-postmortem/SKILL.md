---
name: slow-build-postmortem
description: Explain why a build or pipeline took hours from its logs, timings and config, without changing anything, then check whether the project's own process (expert bar, product brief, alternatives scan) should have caught it.
disable-model-invocation: true
---

# Slow Build Post-mortem

Use this when the user asks "why did this take so long?" about a build, image, release or pipeline that has already run, often several times. It also fits when side problems appeared along the way, such as a full disk or a missing basic command. The output is a read-only report. Change nothing.

## When to use

- A build or image pipeline took hours across several attempts.
- The user wants to know the cause and whether their machine is to blame.
- Follow-up: "would a professional team have caught this?" Run part 2 then.

## Part 1: The diagnosis

### 1. Split the time for one round
- Logs often lack per-step timestamps. Say so in one line, then use stage markers in the log plus any timings file (e.g. `timings.json`).
- Give a small table of the stages for the last full round: build, VM or test run, write and verify.

### 2. Count the rounds
- List the attempts by date and time, and name the bug that forced each restart.
- Note which runs reused earlier output and which started from scratch.
- Usually the total comes from rounds × round time, not from one slow step.

### 3. Explain each slow stage from the code and config
Cite `file:line` for each cause. Check these:
- **Reuse/caching:** is an incremental or cache mode present but off by default? Name the env var or flag that gates it.
- **Payload size:** package counts, meta-packages (e.g. `kde-full`), and whether "recommends" are on.
- **Repeated work:** gates that run a step twice, such as an idempotency re-run. Say what they catch and what they cost.
- **Host factors:** known host changes from memory, such as CPU boost being off. Give the size of the effect, not a guess.
- **Output writing:** an uncompressed or full-size image, every block written including empty space, extra copies (installer mode), read-back verification. Compare with an earlier write time if one exists. Name the block-aware tool that would skip empty blocks (e.g. `bmaptool`).

### 4. Compare with how others do it
- Answer "are others faster?" honestly. A from-scratch build of the same payload is slow everywhere.
- Name what the fast ones do differently: a cached base image, rebuilding only the top layer, writing only used blocks.
- Quote the project's own HANDOFF or ROADMAP if it already names the fix.

### 5. Audit disk use and cleanup
- Size the build state and cache dirs. Itemize leftovers: stale test images, caches nothing reads, empty work dirs, download caches elsewhere.
- Note the peak size during a build and any past incident, such as `/tmp` in RAM filling up and the OOM killer taking another service.
- State whether the build cleans up after itself or whether cleanup has been manual and after the fact.

### 6. Trace any "missing basic thing" to its root cause
- Example: a missing `ping`. Compare the tool's package model (mkosi installs only what's listed plus deps) with the distro installer's default sets (Debian's important/standard priorities).
- Look for config comments that show a pattern of patching one missing package at a time.
- Check why the tests didn't catch it. Were they checking login and desktop start but no everyday commands?

### 7. Give the fix order
Give a short numbered list, addressed to whoever owns the repo (its project session). Don't edit it yourself.

## Part 2: The process-gap audit

Run this when asked whether the problems should have been caught earlier.

1. Find the project's process artifacts: the expert bar (`STANDARDS.md`), the product brief (`PRODUCT.md`), any alternatives scan, research notes, design review.
2. For each artifact, check whether it covers the dimensions that failed: build time, reuse between builds, disk budget and cleanup, baseline system completeness.
3. Look at who the expert bar names. A gap often means no named expert owns that dimension. Say which role is missing.
4. Report any step that has no record, e.g. "no alternatives scan on record", and what it would likely have compared against.
5. List what a professional team would have set before the first build: a time budget per build, a cached base, a distro-normal baseline with an everyday-commands test, self-cleaning builds with a disk limit, block-aware writes.
6. Conclude whether the skills fired but lacked a coverage check. If so, propose that check as the process fix.

## Report style
- Open with the direct answer: what caused it, and whether the machine was at fault.
- Use headed sections and one table. Cite `file:line`. Use plain language.
- State plainly that nothing was changed.
