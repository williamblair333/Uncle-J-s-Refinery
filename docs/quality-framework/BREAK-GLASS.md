# Break-glass: merging when branch protection blocks it

Stage 1 item 4. The one documented way to merge a pull request that Gitea's branch protection refuses.

## Who

William only. The merge allowlist on every governed repo holds only `bill`, and the script uses the token from
William's own `git credential fill`. The agent user and the bot account can't run it to any effect: the bot can't
change protection or merge.

## When

1. **The runner is down** (from Stage 1 item 6 on): a required status is missing, so the merge is refused with
   "Not all required status checks successful".
2. **A gate change William has approved:** the PR changes a protected file (this folder, a CI workflow under
   `.gitea/workflows/` or `.github/workflows/`, or `.quality/`), so the merge is refused with
   "Changed protected files". This is how approved changes to the plan, the gates and the tier get merged.

Gitea's API reports `mergeable: true` on PRs blocked by protected files; the refusal only appears at merge time.
Workflow files changed about 10 times on the Refinery since 2026-10-01 and 5 times on spore on 2026-11-30, so
case 2 comes up often.

Don't use it to get past a failed check. A failed check is fixed in the PR, or waived (Enforcement 7).

## The command

Run from a Refinery checkout, when no other session is merging:

`python3 docs/quality-framework/break_glass.py bill/<repo> <pr-number> "<reason>"`

Add `--dry-run` first to see what it will send; it changes nothing.

What it does, in order:

1. Checks the PR is open and finds the protection rule for its base branch. No rule: it stops ("merge normally").
   If any required check on the PR's head **failed** (`failure` or `error`), it refuses before changing anything:
   break-glass covers a missing check, never a failed one.
2. Saves the whole rule to `~/.local/state/quality-framework/break-glass/<time>-<owner>-<repo>-<pr>.json` (mode 600).
3. Records the use on the PR's head commit: a status named `break-glass` whose description is
   `<login>: <reason>`. If that fails, it stops before changing anything.
4. Relaxes only the required statuses and the protected-file list. Push stays off; the merge allowlist and
   "administrators must follow the rules" stay on.
5. Merges the PR (retries for up to 10 s while Gitea rechecks).
6. Puts the saved rule back, whatever happened in steps 4-5, reads it again and compares every field.
7. Appends one JSON line to `~/.local/state/quality-framework/break-glass.log`.

Exit codes: 0 merged and the rule is back; 1 not merged, rule back; 2 stopped before any change;
**3 the rule did not come back**. On 3, restore it by hand from the saved JSON (Gitea web UI → Settings →
Branches, or `PATCH /api/v1/repos/<owner>/<repo>/branch_protections/main` with the saved fields) before doing
anything else.

## How a use is recorded and found

- On the forge: the `break-glass` status on the merged commit, visible on the PR.
- On dma64: the log line and the saved rule.

The `break-glass` status is written before the merge is tried, so on its own it proves an attempt, not a merge;
the audit pairs it with the PR's merged state. William's approval of a gate change is recorded the same way:
the status names his login and reason.

The nightly audit runs at 05:40 on dma64 (`scripts/qf-break-glass-audit.sh`, cron tag `qf-break-glass-audit`,
log `state/qf-break-glass-audit.log`; running since 2026-12-04). Stage 1's acceptance test ("the next audit flags
it") still needs one planned run with the runner stopped. The audit finds break-glass merges from Gitea's own data, not from the log: a merged PR that changed a
protected file, or whose head had no success status for every required context at merge time (a later status
doesn't clear it). That catches a rule relaxed by hand in the web UI too, which leaves no other trace (Gitea keeps no
audit log of protection changes). Each use goes in the weekly digest.

## Tested

2026-12-03 on the scratch repo `bill/qf-restore-canary` (Gitea 1.27.0):

| Case | Result |
|---|---|
| Plain file, valid status | merged |
| `.quality/tier`, `docs/quality-framework/PLAN.md`, `.gitea/workflows/ci.yml`, each with a valid status | refused (405 "Changed protected files") |
| Owner's force-merge of a protected-file PR | refused (405) |
| Protected file and no status | refused (405 "Not all required status checks successful") |
| `break_glass.py` on that PR | merged; rule restored field for field; `break-glass` status on the head; log line written |
| `break_glass.py` on a PR whose required check failed | refused before any change (exit 2) |

Rerun this table after every Gitea upgrade: the file match depends on Gitea's glob code.

## The rules in force (2026-12-03)

`main` on `bill/spore` and `bill/Uncle-J-s-Refinery`: push off, force push off, merges allowed for `bill` only,
administrators must follow the rules, bypass list off. Protected files: `.gitea/workflows/**`,
`.github/workflows/**`, `.quality/**`, and on the Refinery also `docs/quality-framework/**`. Required statuses
are added in Stage 1 item 6, when the runner exists to post them.
