# The engineering bar

**Goal (William, 2026-12-12):** a reviewer of the calibre of Linus Torvalds or Richard Stallman
should look at any of these projects and say, at the least, "this is pretty decent engineering
and coding".

Neither man judges code by vibes. Both wrote down what they expect, so the bar below is built
from those documents, not from guesses about their opinions. Where a rule comes from somewhere
else, it says so.

## Decisions already made

- **Licence.** Tools that could be published use GPL-3.0-or-later. Private repos carry
  "Private. All rights reserved." in the README and no licence file.
- **History.** Rebase feature branches on the remote main before pushing. Don't merge main back
  into a branch.
- **Labels first.** Every repo gets a label, and the bar applies by label:
  - *showcase*: full rubric
  - *maintained*: full rubric minus publication polish
  - *private*: README line, plus tests where there's code
  - *experiment*: Tier 1 only
  - *archive*: banner, then frozen
  - *non-software*: judged as writing
  - *upstream clone*: exempt

  The approved list is kept privately in the gitignored `review/engineering-bar/labels.md`.
- **Visibility.** Gitea's private/public setting is authoritative. GitHub mirrors follow it.

## The rubric

Score each row 0–3:
- 0: missing
- 1: present but weak
- 2: solid
- 3: something a reviewer would point at as good

### Two parts: hygiene and code quality (calibrated 2026-12-12)

The rows below fall into two parts, judged in different ways. A first calibration made the
reason plain. Codex scored GNU hello, pipx, the kernel's bootconfig tool and three of our
repos, cold, with evidence that was spot-checked. Summing all 20 rows didn't separate good
code from weak code: our showcase repo outscored GNU hello, and the kernel tool tied our
experiment. The totals were rewarding paperwork kept inside the repo. Six code-quality rows,
on their own, put the repos in the expected order.

- **Hygiene: S1, S2, S5, S7, T8, B2, B4, and the mechanical part of S4.** A script checks
  these on every repo, with no model needed.
- **Code quality: T4, T5, T6, T7, S8, B1, B3.** A reviewer judges these, model or human,
  with file:line evidence.
- **Judgment-and-history: T1, T2, T3, S3, S6.** A reviewer judges these on a full clone.
  On a clone without its history, T1–T3 are marked "not judged", never 0.
- **CI and release notes count wherever they're enforced** (kernel CI, a GNU release process),
  not only as a file in the repo.

A label's bar is met when its hygiene checks pass **and** its code-quality rows average 2 or
more, with none at 0.

### Half 1: is it good engineering? (Torvalds)

Sources: the Linux kernel's process documents "Submitting patches" and "Linux kernel coding
style", and the kernel's "no regressions" rule.

| # | Row | What a 2 looks like |
|---|---|---|
| T1 | **One logical change per commit** | Each commit does one thing; a reviewer can read it in one sitting |
| T2 | **Commit messages say why** | The problem, why this fix, and what it changes, in plain words. "fix stuff" scores 0 |
| T3 | **Bisectable history** | Every commit on main builds and passes its tests; no back-merges of main into branches |
| T4 | **No regressions** | A behaviour users rely on doesn't change without a deliberate, documented decision; tests guard it |
| T5 | **Short functions, shallow nesting** | Functions do one thing. Deep nesting is treated as a design smell, as in coding-style |
| T6 | **Taste: no special cases** | Data structures chosen so edge cases disappear rather than being patched around |
| T7 | **No needless layers** | Nothing exists "in case"; dead code is deleted, not commented out |
| T8 | **Style is consistent and checked by a tool** | A linter or formatter runs in CI. Here that means shellcheck, ruff and so on, in the spirit of checkpatch |

### Half 2: does it respect its users? (Stallman)

Sources: the GNU Coding Standards, the GNU Maintainers guide and the Free Software Definition.

| # | Row | What a 2 looks like |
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

| # | Row | What a 2 looks like |
|---|---|---|
| B1 | **Tests that mean something** | Tests fail when the behaviour breaks; they don't just run code |
| B2 | **CI that is required** | Tests run on every change, and red blocks the merge |
| B3 | **Errors are loud** | No swallowed exceptions or `|| true` hiding a failure that matters |
| B4 | **Secrets stay out** | Nothing secret is tracked, and a scanner proves it |

## How it gets checked

1. **Calibrate the rubric first.** Score the reference repos named below and three of ours,
   using a reviewer from a different model provider (Codex), working cold. If the scores
   don't separate the known-good references from our weaker repos, the rubric is wrong. Fix
   it before using it.
   - References: GNU hello (it exists to show the GNU standards), one small program from the
     kernel's tools directory, and one small, well-regarded independent tool.
2. **Tracer review.** For each showcase repo, the reviewer picks one recent change and follows
   it from request to PR, tests, CI, merge and docs. Gaps along that path count.
3. **Re-score every quarter.** Keep the scores, so "decent" is a trend rather than one review.

### The hygiene check: `just hygiene`

`scripts/repo_hygiene.py` checks the hygiene rows offline on local checkouts. It needs no
model and no network. Run `just hygiene` to check every repo directly under `/opt/proj`,
`just hygiene PATH...` for chosen repos, and add `--json` for machine output or `--strict` to
exit 1 on any failure. A `.pem` or `.key` counts as a secret only if it holds a private key;
public CA certificates pass. A failure always names the file it looked for.

## Order of work

1. **Cheap wins across the portfolio:**
   - licences
   - READMEs that say purpose, how to run, and the label
   - CI for repos that have tests but nothing to run them
   - `--help`/`--version` on tools
2. **Taste pass on the Refinery, subtraction first.** Every hook, skill and script must answer
   "why does this exist?" and show evidence that it fires. Merge or delete the rest. This is
   the QF Stage 4 inventory with a sharper test.
3. **XP as the daily loop,** so new work meets the bar by default. The base is the `xp-pair`
   skill draft with six changes:
   1. a second model as navigator
   2. call the superpowers TDD, debugging and verification skills instead of restating them
   3. acceptance criteria as runnable tests
   4. stories sized to the model that will do them
   5. our PR flow plus a short hard-stop list
   6. a red/green baseline before it ships
4. **Gaps from the framework review,** only where a label's tier calls for them:
   - short decision records (ADRs)
   - tested restores
   - property or mutation tests for critical code
   - SBOM/provenance for what we publish
   - SLOs for Autark's services

## Who does what

- **Each project's own session** does its repo's retrofits; requests go to that session or its
  `requests/inbox/`.
- **QF Stage 4** owns the Refinery retrofit and the inventory.
- **This document** is the bar both work to.
- **William** approves labels, licences for anything new, and anything that deletes.
