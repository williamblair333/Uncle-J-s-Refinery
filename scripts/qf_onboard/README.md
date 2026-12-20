# QF onboarding for bill's Gitea repositories

William runs `bash ~/qfonboard apply` once per batch. Both modes use one browser
OAuth2 PKCE sign-in to include private repos and verify bill's admin identity.
After X3, nightly discovery can alert but cannot apply protection. A new repo
can remain unprotected until the next sign-in.

## Install and run

The manager builds from the root of a reviewed, clean checkout at the approved
merge commit. Keep that checkout in place. Rebuild after a HEAD or policy change.
Use Python 3.11+ and the registered qf-cli OAuth client used by qfmc.

```bash
umask 077
python3 -B scripts/qf_onboard/make_qfonboard.py > ~/qfonboard.new &&
  mv ~/qfonboard.new ~/qfonboard
bash ~/qfonboard plan
bash ~/qfonboard apply
```

Plan is optional and read-only on Gitea. Each invocation signs in separately.
The wrapper uses [make_qfmc.build](../qf_merge/make_qfmc.py) and the
[qfbg shell](../qf_bg/qfbg-wrapper.sh) to check bill, Git root, HEAD, dirty
and flagged files, and SHA-256 pins. It executes verified bytes under isolated
Python. [qfbg](../qf_bg/qfbg.py) supplies the lock shared with break-glass,
dump guard and module loader. [qfmc](../qf_merge/qfmc.py) supplies the
[OAuth login](../qf_merge/oauth_login.py), API client and drift-list parser.

## Policy

Review [qf-onboard.toml](../../config/qf-onboard.toml) before apply.

* `exempt` lists exact repo names, including upstream clones without a Gitea
  fork flag. Add those manually before building. The qfmc probe must keep
  its no-standing-access invariant. Archived repos, mirrors and forks are
  automatically exempt.
* `cutoff` is an offset-aware timestamp at the end of the bulk import day
  (UTC). Plan reports dormant candidates, including repos with no branches.
* Review candidates and add only approved exact names to the top-level
  `archive` list. Rebuild after the config change and rerun plan. Apply
  prints the archive set before writing. Only unarchived bill-owned repos
  outside the [drift list](../../config/qf-drift-repos.txt) qualify. Drift
  list comparisons ignore case. Apply checks all branches and reports a
  skip for recent commits or an unavailable history. Candidates outside
  `archive` stay untouched.
* `default_tier` is `sketch`. In `[tiers]` set exact repo names to `sketch`,
  `tool` or `critical`. Quote names containing dots. Review stakes before
  opening tier PRs.

For active repos the plan shows the actual default branch and API changes.
Apply grants each account in `collaborators` (qf-merger and agent-bot) missing
write access, even on listed repos. It journals and verifies each grant
before whitelisting bill and
qf-merger, as in qfmc.configure and qfmc.protection. Gitea drops users
without write access. Apply preserves whitelist-only pushes, disables
unrestricted and force pushes, blocks admin
override and adds [audit-required paths](../qf_drift_audit.py) including
the Refinery's extra docs path. Existing whitelist users and extra patterns
remain. Gate statuses, approvals and repository contents are left alone.

Discovery reports `AGENT CANNOT PUSH` when agent-bot lacks write access on a
listed repo. Gitea accepts [read scope for GET](https://github.com/go-gitea/gitea/blob/main/routers/api/v1/api.go#L278-L284).
The [permission handler](https://github.com/go-gitea/gitea/blob/main/routers/api/v1/repo/collaborators.go#L245-L248)
requires a repository or site admin to inspect another user. The audit checks
the default branch from inventory and falls back to main, master, then trunk
when the branch is unavailable.

See [PLAN lines 30–79](../../docs/quality-framework/PLAN.md#L30-L79)
and [rollout scope](../../docs/quality-framework/PLAN.md#L221-L226).

## Verify, finish and undo

Check `~/.local/state/quality-framework/` for START/DONE and exit code in
`william-run.log`, timestamped intents and readbacks in `qfonboard.jsonl`,
and `qfonboard-tiers.json` with the cumulative `tiers` map and pending
`drift_list_add` names carried forward until listed. On failure
inspect the last intent and Gitea state. Earlier writes remain, including
any partial change to the failing repo. Rerun plan then apply to resume.
A successful repeat should show governed or exempt and no forge writes.

The agent worker should check existing tiers, open separate approved
`.quality/tier` PRs where needed, arrange required gate statuses, and propose
the `drift_list_add` names in a PR for `config/qf-drift-repos.txt`. After review
and merge, the worker running as bill can refresh the baseline from the updated
checkout with `bash scripts/qf-drift-audit.sh --update-baseline`.
Verify with `bash scripts/qf-drift-audit.sh --check`. Nightly uses the existing
alert limits and deduplication. Unless `GITEA_TOKEN` is set, a missing,
unreadable or empty configured token file fails the audit with
`drift token missing`. Pending names get an informational line only
while their live default branch meets the protection spec.

For manual undo, work backwards through the journal in Gitea settings.
Unarchive only repos archived by this run. Delete only rules created by POST.
Restore PATCH values from `previous`. When restoring `enable_push`, also
restore `enable_push_whitelist`, `push_whitelist_deploy_keys` and
`push_whitelist_usernames`. Restore prior collaborator permission or remove new
grants. Reconcile the manifest and any merged enrollment PRs separately.
Verify with plan and the audit before accepting any baseline change.
