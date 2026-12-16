# QF 3.4: random re-check

A second reader, one that didn't build the figure, re-checks a sample of the figures in each pull request. The
evidence gate (3.3) has already proved each figure rebuilds, is watertight, has no lead-line crossings and meets the
sheet margins. This adds the checks code can't make: that the numerals match the description, and that the exploded
figure's labels are consistent with the part names.

`recheck.py` is stdlib only and has no repository-specific names. The model checks one thing, **N**
(37 CFR 1.84(p)(5)): the figure's numeral map ⇔ the parts its `SOURCE.md` names. The exploded view and the sheet
margins are checked by code in the 3.3 evidence gate, so their columns show "-". The checker is Heretic, reached
through Stage 2's `review.py` transport, with the same quota ledger and runaway guard (gate `recheck`).
Before any call, `check` refuses a figure whose `numerals.json` doesn't match evidence.toml `hashes.numerals`
(`pin-mismatch`), or whose inputs are symlinks, and a figure with no `SOURCE.md` (`no-spec`).
Code decides first: if `SOURCE.md`'s front matter has a `numerals:` block, `precheck_n` compares it with
`numerals.json` and settles unnamed groups (`part-unlabelled`), duplicate names or extra numerals
(`numeral-extra`) and missing numerals (`numeral-missing`) with no model call. Those records show checker `code`
and prompt `-`. **Code never decides PASS.** Both lists come from the builder, so even when they agree the model
reads the description's prose body (front matter stripped) against the map. Its record notes the code agreement
in the ledger reason.
Design note: `~/qf-drop/stage3/3.4-design.md` (approved by the QF manager, 2026-12-12).

## The rules

- **Batch** = one pull request. **Population** = figures with a changed file under `figures/<name>/`.
- **Sample** = 1 in 5, at least 1: `k = max(1, ceil(N/5))`. A PR that changes no figure passes with code
  `no-figures` and still gets one ledger row, so the required check never waits forever.
- **Seed** = `sha256("qf-recheck/2|repo|PR|BASE|nonce")`. The nonce is 128 random bits the runner makes on its first
  run for a PR+BASE and keeps in the ledger, so the builder can't work out the draw before pushing. The head commit
  isn't in the seed, so amending commits doesn't change the draw.
- **Recorded first**: the runner writes each draw to the ledger before any review starts. A run that dies halfway
  still checks every drawn figure next time.
- **Sticky**: a figure drawn once stays drawn for that PR while it's still in the PR. New figures are drawn 1 in 5
  among the new ones only. A rebase (new BASE, new nonce) can only add figures to the sample. When drawn figures
  leave the PR, the sample is topped up to 1 in 5 of what remains.
- **After a FAIL**, every figure in the PR is checked. A figure whose latest check anywhere in the repo is FAIL is
  always in the sample, in any PR, until a later check passes.
- **Known limits**: a figure is identified by its folder name, so a renamed figure counts as new and is drawn 1 in 5
  (a FAILED figure is still forced in under its old name). A PR that drops every figure after a FAIL passes as
  `no-figures`; the FAIL stays on those figures for the next PR that touches them.
- **Verdicts**: all three checks "yes" is PASS. Any "unsure" is FAIL `unsure` until William clears it. Any "no" is
  FAIL with its code. A malformed answer, a checker that's down or a timeout is ERROR. ERROR is never PASS, and
  merges block.

## William's signed row (3.4b)

William settles a drawn figure himself with a signed statement, for an `unsure` FAIL or while Heretic is down.

- The statement is one line: `qf-recheck-william/1|repo|PR|figure|tree|verdict|code`. `tree` is the git tree hash of
  `figures/<figure>` when he signs. It binds his verdict to the figure's content, so committing the statement
  doesn't invalidate it, and any later change to the figure does. PASS carries code `-`. FAIL carries a fail
  code. He never writes ERROR or `unsure`.
- He signs with his FIDO `ed25519-sk` key. Every signature requires touch and user verification (PIN).
  The judge refuses (`william-bad`) any `allowed_signers` file unless every key line names `william`,
  carries exactly the option `namespaces="qf-recheck"` and uses `sk-ssh-ed25519@openssh.com` or
  `sk-ecdsa-sha2-nistp256@openssh.com`. ssh-keygen's allowed_signers format has no `verify-required`
  option (it stops with "bad options: unknown key option"), so the PIN is checked in the signature itself:
  after ssh-keygen verifies it, the judge reads the security-key flags byte and requires both user
  presence (touch, 0x01) and user verification (PIN, 0x04).
  So a plain key, a touch-only signature, `no-touch-required`, `verify-required`, `cert-authority`, another
  principal or a key blob whose type disagrees with its line never verifies.
- The statement and its signature go on the PR branch as data:
  `.quality/recheck-william/<PR>-<figure>.txt` and `.txt.sig`.
- The judge verifies the signature with `ssh-keygen -Y verify -n qf-recheck -I william` against
  `.quality/william.allowed_signers` from **BASE**. That file is under the protected `.quality/**`, so it changes
  only by break-glass.
- A valid statement for this repo, PR and figure, matching the figure's tree at HEAD, becomes the row
  (checker `william`, no model call). A statement signed for an older version of the figure is set aside, and
  the model checks the figure. Anything else is ERROR `william-bad`: a bad or missing signature, no
  `allowed_signers`, another PR or repo, a symlink, an edited line. It never quietly falls back to the model.
- His PASS becomes the figure's latest verdict, so it also clears the "always drawn after a FAIL" rule.

Sign, after the figure's last commit is pushed (the figure folder must be clean), in his own checkout:

```
python3 .quality/recheck/recheck.py william-sign --repo owner/name --pr 18 --figure memweave \
  --verdict PASS --code - --key ~/.ssh/id_ed25519_sk
```

Then commit both files to the PR branch and push. The next qf-recheck run reads them.

## The ledger and the repo log

- The ledger is the source of truth: `/var/lib/ci-qfgate/qf-review/recheck.jsonl` on the runner host, next to the
  review quota ledger. Only the job's BASE-commit judge appends to it, under `flock`. No pull request code runs in
  the job.
- It exists only on this machine. It joins the off-machine backup when that lands (Refinery `project_backup-gap`).
- The repo keeps a copy, `.quality/recheck-log.md`. Its header records the ledger's line count and sha256 at the time
  of the refresh. The check passes when the copy is an exact render of the ledger's first L lines. A copy that's
  behind passes. A changed row, an extra row, a rewritten ledger or a lost ledger fails with `log-mismatch`.
- Rows hold names, short hashes and fixed codes only. The checker's free-text reason stays in the ledger and never
  reaches the job log or the repo, because the figure repositories are local-only.

## Commands

```
python3 recheck.py plan --ledger L --repo owner/name --pr 18 --base <sha> --changed changed.txt
python3 recheck.py check --config review.toml --quota-ledger Q --ledger L --repo owner/name --pr 18 \
  --base <sha> --head <sha> --figures-root figures --plan-json plan.json
python3 recheck.py record --ledger L --record rec.json
python3 recheck.py render-log --ledger L > .quality/recheck-log.md
python3 recheck.py check-log --ledger L --log .quality/recheck-log.md
```

`plan` (also takes `--head`) writes the nonce record and the draw record, and prints only the mode, sample and
counts. It never prints the nonce or the seed. Running it twice gives the same draw and adds no second record.
`check` reads the draw from the ledger, and refuses a plan file that disagrees with it. It appends one record per
sampled figure and prints only `<figure> <verdict> <code>`. It exits 0 when everything passes, 1 on any FAIL,
2 on any ERROR. The checker's reason goes only into the ledger.
`record` refuses any record outside the schema: names, hashes, codes and timestamps are all checked, so nothing
free-form reaches the table. Exit codes: 0 ok, 1 `check-log` mismatch, 2 error.

### Refresh the repo log by hand

1. On the runner host, as `ci-qfgate`, render the log to a temporary file:

   ```
   sudo -u ci-qfgate python3 recheck.py render-log --ledger /var/lib/ci-qfgate/qf-review/recheck.jsonl > /tmp/recheck-log.md
   ```

2. Copy it to `.quality/recheck-log.md` in the figure repository, on a branch.
3. Open a pull request. Its qf-recheck run checks the copy against the ledger.

**Undo:** revert that commit. The ledger itself is never edited by hand.

## Deploy

1. In the figure repository, vendor `recheck.py` and `prompts/recheck.md` under `.quality/recheck/`.
   Copy [Stage 2's review.py](../../stage2/review/review.py) to `.quality/review/review.py` and
   [recheck.example.toml](deploy/recheck.example.toml) to `.quality/recheck.toml`. Land these files
   on the base branch first. The workflow loads the judge and its configuration from BASE.
2. Copy [qf-recheck.yml](deploy/qf-recheck.yml) verbatim to `.gitea/workflows/qf-recheck.yml`.
   This protected path requires a break-glass merge.
3. Use a repo-level `qf-review` runner registered to the figure repository with the
   [Stage 2 runner configuration](../../stage2/review/deploy/runner-config.yaml). The Stage 2
   script lives in the QF operator's drop folder outside this repository. For the `anatomy`
   instance, run the following commands in order.

   ```sh
   review-runner.sh up anatomy
   review-runner.sh status anatomy
   review-runner.sh status
   ```

   Confirm that the anatomy runner is online and that the last command still shows qf-voice online.
   To undo the anatomy runner startup, run `review-runner.sh down anatomy`.
4. Log the ledger permission probe and two proof batches in order, a real FAIL followed by a real
   PASS. Only after all three results are logged, require `QF recheck / recheck (pull_request)`
   in branch protection.

## Tests

```
.venv/bin/python -m pytest -q docs/quality-framework/stage3/recheck/test_recheck.py
```

These are synthetic only: no figure repository content. They cover the seed and draw, the nonce under 12 racing
processes, a refused torn ledger, stickiness, rebases, interrupted runs and top-ups, FAILs within a PR and across the
repo, schema checks, verdict mapping, pinned inputs and every log-mismatch case. CI runs only `tests/`, so run these
by hand.
