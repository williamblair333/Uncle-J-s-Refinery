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
3. **Gate bootstrap:** a PR fixes the gate itself, but the current gate on the gate repo's `main` fails
   the PR, so it can never pass. Follow [Gate bootstrap procedure](#gate-bootstrap-procedure).

Gitea's API reports `mergeable: true` on PRs blocked by protected files; the refusal only appears at merge time.
Workflow files changed about 10 times on the Refinery since 2026-10-01 and 5 times on spore on 2026-11-30, so
case 2 comes up often.

Outside a gate bootstrap, fix a failed check in the PR or use a waiver (Enforcement 7).

## The command

Run from a Refinery checkout, when no other session is merging:

`python3 docs/quality-framework/break_glass.py bill/<repo> <pr-number> "<reason>"`

Add `--dry-run` first to see what it will send. It changes nothing on the forge, but it does the reads, can refuse,
and saves the local rule snapshot when the checks pass.

What it does, in order:

1. Checks the PR is open and finds the protection rule for its base branch. No rule: it stops ("merge normally").
   If any required check on the PR's head **failed** (`failure`, `error` or `warning`, matched with Gitea's globs),
   it refuses before changing anything:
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

## Gate bootstrap procedure

Gate bootstrap, including dry runs, requires William’s effective UID (set as digits in `QF_WILLIAM_UID` or taken from the owner of the script’s Refinery checkout `.git`) and explicitly refuses the `agent` Unix login.

1. William approves the PR's exact head commit. If the head changes, William reviews and approves it again.
2. William runs `python3 docs/quality-framework/gate_bootstrap.py <owner>/<repo> <pr> "<reason>"` from a
   Refinery checkout when no other session is merging. The dry run shows the head's latest statuses
   and discards its copy of the protection rule.
3. William repeats the command with `--apply`. The tool saves and briefly deletes the `main`
   protection rule, merges the approved head, then re-creates the rule even if the merge fails.
   It reads the restored rule back and compares every field except timestamps. If verification fails
   (exit 3), restore the rule from the saved JSON in Settings → Branches before doing anything else.

The merge commit carries `Merged-by: gate_bootstrap.py` and the reason. The tool retains the rule
snapshot and appends a `gate-bootstrap` entry to the shared break-glass log with the head, reason,
merge and restore outcomes, and snapshot path. The audit flags the commit marker as `gate_bootstrap`
and includes the matching log entry when available. It also flags missing scoped checks when
configured with `--scoped-required`.

## Scoped required checks

These checks come from the org-level Scoped Workflows registration. Gitea omits them from branch
protection's `status_check_contexts` and exposes no API for the registration. Pass the required glob
for each governed org to the audit, repeating `--scoped-required "<owner>=<glob>"` as needed.
For the canary, use `--scoped-required "qf-canary=qf-canary/qf-a2-canary-gates: QF gate / *"`.
The audit checks for a matching success on each merged PR's head at merge time. See the
[canary wiring lessons](#wiring-lessons-a2-canary-2026-12-07) before registering a workflow.

### Break-glass can't merge past a Required Scoped Workflow (AT7, 2026-12-10)

Route A2 (a Scoped Workflow marked Required) has no automated emergency path. Gitea enforces a
Required scoped context even when the branch rule's own status check is off
(`services/pull/commit_status.go`, `IsPullCommitStatusPass` calls `EffectiveRequiredContexts`).
With the gate runner down, that context stays pending, so `break_glass.py` gets
405 "Not all required status checks successful" after relaxing the rule. AT7 on the canary showed
this on PR #20, as the #602 incident had on 12-07.

Gitea has no API that lists Scoped Workflow settings, so tell `break_glass.py` which ones are Required:
`--scoped-required "<owner>=<glob>"` (repeatable), or `QF_SCOPED_REQUIRED` with entries separated by `;`,
the same form the nightly audit uses. For the canary that is
`qf-canary=qf-canary/qf-a2-canary-gates: QF gate / *`. The script refuses before changing anything
when a known pattern has no status yet, or any status that isn't green (Gitea counts `skipped` as green
and `warning` as a failure). A context that only looks scoped (`owner/repo: ...`) and isn't green gets
a warning, and the script goes on. If the merge then gets that 405, the script says the same thing. The options:

1. The owner unticks Required on the org's (or user's) Scoped Workflows page. Drop that pattern from
   `--scoped-required` / `QF_SCOPED_REQUIRED` (or the local check still refuses), then run break-glass again.
   Tick Required again afterwards.
2. William's decision only: the delete-rule route via `gate_bootstrap.py`. Gitea skips every
   status check, scoped ones included, when no rule matches the branch. That defeats the
   Required setting William chose, so neither the tool nor an agent takes this route on its own.

Route B (a per-repo workflow whose contexts sit in branch protection) keeps its contexts in the rule, so
break-glass can relax them; Refinery #619 merged through break-glass the same day with its runners up.
Break-glass with a route-B runner down is tested by AT7-B.

## Wiring lessons (A2 canary, 2026-12-07)

- Register Scoped Workflows at org level. User-level registration gates every repo the user owns.
  On the org page, enter the bare repo name.
- Pre-flight the covered repo set before ticking Required and check for stray queued runs.
  The gate repo needs its own runner.
- Have `agent-bot` author gate PRs because Gitea forbids self-approval. Approve a first-time
  contributor's fork-PR run once per repo.
- Write gate changes that pass the current gate. Use a bootstrap only when the current gate cannot
  pass the fix.
- Prove pinning with a content marker. Gitea leaves `workflow_ref` and `workflow_sha` empty.

## How a use is recorded and found

- On the forge: the `break-glass` status on the merged commit, visible on the PR.
- On dma64: the log line and the saved rule.

The `break-glass` status is written before the merge is tried, so on its own it proves an attempt, not a merge;
the audit pairs it with the PR's merged state. William's approval of a gate change is recorded the same way:
the status names his login and reason.

The nightly audit runs at 05:40 on dma64 (`scripts/qf-break-glass-audit.sh`, cron tag `qf-break-glass-audit`,
log `state/qf-break-glass-audit.log`; running since 2026-12-04). Stage 1's acceptance test ("the next audit flags
it") still needs one planned run with the runner stopped. The audit uses Gitea data to flag merged PRs that
changed a protected file or lacked a successful status for a required context at merge time. A later status
doesn't clear the finding. These checks also catch rules relaxed by hand in the web UI. Each use goes in
the weekly digest.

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

2026-12-07, `qf-canary/qf-a2-canary-gates` #2, gate bootstrap merged, rule restored field for field.

## The rules in force (2026-12-03)

`main` on `bill/spore` and `bill/Uncle-J-s-Refinery`: push off, force push off, merges allowed for `bill` only,
administrators must follow the rules, bypass list off. Protected files: `.gitea/workflows/**`,
`.github/workflows/**`, `.quality/**`, and on the Refinery also `docs/quality-framework/**`. Required statuses
are added in Stage 1 item 6, when the runner exists to post them.
