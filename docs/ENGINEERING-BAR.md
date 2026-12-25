# The standard

**Goal (William, 2026-12-24):** any project can be handed to an AI and the result trusted without
William policing it. An expert in that field would respect the work.

William accepted this on 2026-12-24. It replaces the 2026-12-12 engineering bar: that page's goal,
pass mark and scores are gone, and its 20 rows stay below as an unscored checklist for software.
[The trial](#the-trial) of a new way of working ended on 2026-12-24 with the result *stop*, so changes
are built plain test-first. The points below still hold, and projects are now brought up to them.

## The points

**Every project**

1. It should exist. Someone is worse off without it, and nothing available already does most of the job.
2. It does its job. Who it's for and what success means are written before building, then proven.
3. It meets a named standard from its own field and is compared with named good examples.
4. Someone other than the builder reviewed the final version.
5. A stranger can use it and take it over from the documents alone.
6. It's honest. Failures are visible and claims have evidence.
7. You can tell when it stops working.

**Software also**

8. It's simple, clear and cheap to change.
9. Every bug gets a test before it counts as fixed.
10. It survives bad input, crashes and power loss, and its data can be restored.
11. It's secure and respects its users.

**Across projects**

12. Each piece of knowledge lives in one place.
13. Look for something existing before building.
14. Parts are small, do one thing well, and can be used without the rest.

### Which projects

- **Private projects** meet all of it except what only matters for publishing, such as a public
  licence. The most private ones stay off cloud models altogether. A local model
  reviews them, and because it's weaker they come up more often in the weekly sample.
- **Experiments** meet points 1, 2 and 6 only, until William relies on one or someone else uses it.
  Autark gets the full standard.
- **Public projects** labelled *showcase* meet all of it. Those labelled *maintained* can skip
  publication polish.
- **Archived repos** get a banner and are frozen. **Clones of other people's projects** are exempt.
- **Work that isn't software**, such as writing, follows the "every project" and "across
  projects" points.

Each repo has a label that says which of these it is, and its README shows it. William approves
the labels, and the list is kept privately in the gitignored `review/engineering-bar/labels.md`.

## Words with a fixed meaning

- **Serious:** loses or corrupts data; says it worked when it didn't; leaks something private; has
  a security hole; is unsafe; breaks something that used to work; or doesn't do its stated job.
- **Reviewed:** the final version was reviewed by something other than its builder, with a record
  of the version and what was looked at. A later change needs its own review.
- **Done:** every check passes, the final version was reviewed, and no serious reproducible problem
  is open. There are no scores.

## Checks

- Checks are written from what William wants, before the code, and never from the code.
- Some are hidden. The builder sees pass or fail, plus the failing input if it's needed. An input
  shown to a builder is no longer hidden, so a new one replaces it.
- Hidden checks are kept and run where no builder can read them. That place isn't chosen yet.
- A builder can always say "this check is wrong". William rules on it.
- A change is blocked if a check that passed now fails, or if a problem count goes up.
- Findings give the exact place. Anything reproducible counts, even if only one reviewer found it.
  Matters of taste are flagged and never block.
- Old problems get a date. After 90 days they block the next change, or William accepts them as
  permanent. The 90 days is a rule of thumb.
- Every real failure becomes a new check.

## Sharing

**There is one x. Every project that needs it points to it, from the second project on, and nobody
keeps a copy.**

- Everyone uses the current version. An update goes to all users at once and lands where their
  checks pass. A failure gets fixed, not left behind.
- **A project keeps its own version only for a damning reason:** x can't do the job, and changing x
  would break it for the others or make it unsafe. "Easier", "faster to write" and "slightly
  different" don't count. The reason is written down next to the copy, the reviewer checks it, and
  it's looked at again when x changes.
- Whole tools run through the owner's recipe ([the tools standard](TOOLS-STANDARD.md)): directly if
  they change nothing, by request if they change the owner's system.
- If x fills up with special cases for each user, that's a sign it's really two things: split it.
- A script shows the builder what already exists before it starts, and the reviewer looks for a
  second copy of the same job.

## What William does

- **Before a build**, only for a new project or a change to what a project does: approve that it
  should exist, what he wants, and the hidden examples. Bug fixes don't need it.
- **15 minutes a week:** look at one or two finished pieces picked by a script, weighted towards
  critical and public projects, plus one change the AI judged as not needing him. The AI lists all
  of those, and asks when it's unsure. A serious find means more checks that week. Ten clean random
  samples still allow a failure rate of up to 26%.
- **When asked:** rule on "this check is wrong", and approve critical changes, labels, licences for
  anything new, and anything that deletes.

Each project's own session does the work of bringing its repo up to the standard. Requests go to
that session or to its `requests/inbox/`.

## The trial

The way of working has to beat plain test-first development before it's adopted. These rules were
fixed on 2026-12-24 and don't change once the trial starts.

- 10 small real changes from about 5 projects, at least one of them not software.
- Each change is built twice, in fresh sessions from the same starting point: once this way, once
  plain test-first. Neither session sees the other's work.
- **Main measure:** the share of hidden evaluation checks passed. A tie isn't a win.
- Something that builds neither version writes the evaluation checks before both builds. They are
  separate from the hidden checks the process uses itself, or it would be graded on questions it
  had practised on.
- Also recorded: serious problems, William's minutes (timed), and restarts because the want was wrong.

| Wins out of 10 | Result |
|---|---|
| 8 or more | Adopt it |
| 6 or 7 | Unproven: keep only the cheap parts |
| 5 or fewer | Stop |

Luck alone gives 8 or more 5.5% of the time. If the process truly wins 70% of the time, it still
misses 8 about 62% of the time.

### Result, 2026-12-24: stop

Both versions of a change got the same share of hidden checks right in 7 of the 10 changes. The other
three rest on checks that seem to have failed good work. They look like ties too, but nobody ruled on
them, because it can't matter: 3 wins at most is still "5 or fewer".

- The new way added outside checks, a review by another model, fix rounds and a second review. The
  hidden checks show no gain from that.
- **What this doesn't show:** only the versions built the new way were reviewed. The review still
  listed serious problems in two of them after three rounds. The plain versions may have as many;
  nobody looked. So the review of the final version stays, because *Done* asks for it.
- **A lesson about checks:** three of the ten sets of hidden checks seem to have failed good work, by
  faking only one tool, or by looking for exact words. Try a check on a second correct solution before
  trusting it.

**Order after the trial:** the Refinery (finished completely), gitea, autark, one private project
William named, the other projects in use with public ones first, then experiments.

**Carried over from the old page.** These were planned there. Each one was decided on 2026-12-25, now
that the trial has a result.

To do:

- **Refinery inventory.** Every hook, skill and script says why it exists and shows evidence that it
  fires. `just hook-bench` counts how often hooks and skills fire, and `docs/SKILLS.md` lists the
  skills, so this needs a report built on those, not a new tool. What never fires is proposed for
  merging or deletion.
- **Tested restores**, for Gitea and Autark first. A backup nobody has restored isn't known to work.
- **Service targets for Autark**, written as part of its own round.
- **Licences, READMEs, CI, `--help` and `--version`**, in each repo when it's next changed, not in one
  sweep. `just hygiene` shows what's missing.

Retired:

- **The pair-programming skill** (`xp-pair` draft). It overlaps with the way of working that was
  tried, and that trial ended with "stop".
- **Separate decision records.** The reason for a change belongs in its commit message and PR (row
  T2). A second place would go out of date.
- **Property and mutation tests as a rule.** They stay available for code where a wrong answer is
  costly, such as parsers in guards. A bug fix needs a test that fails without it either way.
- **Provenance for what we publish.** The one project with built files in its latest GitHub release
  publishes study decks, not programs. This comes back when a repo publishes something people run.

## Checklist for software

The rows come from what Linus Torvalds and Richard Stallman's projects published, not from guesses
about their opinions. A reviewer, model or human, uses them to find problems and gives file:line evidence. For at least
one recent change per showcase repo, the reviewer follows it from request to PR, tests, CI, merge
and docs; gaps along that path count. The rows aren't scored: a 2026-12-12
calibration tried that, and the scores didn't put known-good projects first. The kernel tool scored
below one of our own repos, on the code rows as well as in total.

House rules that go with it:

- **Licence.** Tools that could be published use GPL-3.0-or-later. Private repos carry "Private.
  All rights reserved." in the README and no licence file.
- **History.** Rebase feature branches on the remote main before pushing. Don't merge main back
  into a branch.
- **Visibility.** Gitea's private/public setting is authoritative. GitHub mirrors follow it.
- **CI and release notes count wherever they're enforced**, not only as a file in the repo.
- T1, T2, T3, S3 and S6 are judged on a full clone. Without the history, T1 to T3 can't be judged.

### Is it good engineering? (Torvalds)

Sources: the Linux kernel's process documents "Submitting patches" and "Linux kernel coding
style", and the kernel's "no regressions" rule.

| # | Row | What good looks like |
|---|---|---|
| T1 | **One logical change per commit** | Each commit does one thing; a reviewer can read it in one sitting |
| T2 | **Commit messages say why** | The problem, why this fix, and what it changes, in plain words. "fix stuff" doesn't pass |
| T3 | **Bisectable history** | Every commit on main builds and passes its tests; no back-merges of main into branches |
| T4 | **No regressions** | A behaviour users rely on doesn't change without a deliberate, documented decision; tests guard it |
| T5 | **Short functions, shallow nesting** | Functions do one thing. Deep nesting is treated as a design smell, as in coding-style |
| T6 | **Taste: no special cases** | Data structures chosen so edge cases disappear rather than being patched around |
| T7 | **No needless layers** | Nothing exists "in case"; dead code is deleted, not commented out |
| T8 | **Style is consistent and checked by a tool** | A linter or formatter runs in CI. Here that means shellcheck, ruff and so on, in the spirit of checkpatch |

### Does it respect its users? (Stallman)

Sources: the GNU Coding Standards, the GNU Maintainers guide and the Free Software Definition.

| # | Row | What good looks like |
|---|---|---|
| S1 | **Clear licence** | A LICENSE/COPYING file (GPL-3.0-or-later) or the private line; no unlicensed public code |
| S2 | **`--help` and `--version`** | Every command-line tool answers both, as the GNU standards require |
| S3 | **Error messages a user can act on** | They name the program and the problem, in the GNU `program: file:line: message` style where it fits |
| S4 | **A manual a user can follow** | The README or docs say what it is, how to install, run and undo it, without reading the source |
| S5 | **A changelog** | A user can see what changed between versions |
| S6 | **Works without someone else's server** | The core job runs locally. Cloud services are optional, and the docs say which parts need them |
| S7 | **Reproducible from source** | One documented command builds and tests it on a clean machine (`just test` here) |
| S8 | **No arbitrary limits, robust input handling** | It handles big or odd input without silent truncation or a crash |

### Shared rows (both would ask)

| # | Row | What good looks like |
|---|---|---|
| B1 | **Tests that mean something** | Tests fail when the behaviour breaks; they don't just run code |
| B2 | **CI that is required** | Tests run on every change, and red blocks the merge |
| B3 | **Errors are loud** | No swallowed exceptions or `\|\| true` hiding a failure that matters |
| B4 | **Secrets stay out** | Nothing secret is tracked, and a scanner proves it |

## The hygiene check: `just hygiene`

`scripts/repo_hygiene.py` checks the rows S1, S5, S7, T8, B2, B4,
the `--version` half of S2 and the mechanical part of S4 offline on local checkouts. It needs no
model and no network. Run `just hygiene` to check every repo directly under `/opt/proj`,
`just hygiene PATH...` for chosen repos, and add `--json` for machine output or `--strict` to
exit 1 on any failure. A `.pem` or `.key` counts as a secret only if it holds a private key;
public CA certificates pass. A failure always names the file it looked for.
