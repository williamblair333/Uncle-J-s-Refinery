# Quality-framework runbooks

For operators setting up, checking, or removing the Refinery’s quality-framework tools. Run the examples from the checkout root as the account that will use the tool. HANDOFF and CHANGELOG are logs. Use these runbooks for operating instructions.

## Contents

- [Must-act alerts](#must-act-alerts)
- [qf-alert](#qf-alert)
- [Weekly digest](#weekly-digest)
- [Drift audit](#drift-audit)
- [Public mirror push](#public-mirror-push)
- [Break-glass merge](#break-glass-merge)
- [Break-glass audit](#break-glass-audit)
- [Rate limits](#rate-limits)
- [State rotation](#state-rotation)
- [Worktree cleanup](#worktree-cleanup)
- [QF off switches](#qf-off-switches)
- [Guard off switches](#guard-off-switches)
- [Cron catch-up](#cron-catch-up)
- [gitea_pr](#gitea_pr)
- [Leak scan](#leak-scan)
- [Host report](#host-report)
- [Offline smoke](#offline-smoke)
- [Recall bench](#recall-bench)
- [Hook bench](#hook-bench)
- [Stack-alert upgrades](#stack-alert-upgrades)
- [Lock drift](#lock-drift)
- [Doc claims](#doc-claims)
- [Changelog and handoff fragments](#changelog-and-handoff-fragments)
- [Clean-install gate](#clean-install-gate)
- [Idempotence gate](#idempotence-gate)
- [sudo-handoff-check Stop hook](#sudo-handoff-check-stop-hook)
- [handoff-watch-check Stop hook](#handoff-watch-check-stop-hook)
- [Memweave WAL](#memweave-wal)
- [Telegram bots](#telegram-bots)
- [Telegram work spool](#telegram-work-spool)
- [Repo scout on the agent account](#repo-scout-on-the-agent-account)
- [Invention guard](#invention-guard)
- [RAM gate](#ram-gate)
- [Project retirement](#project-retirement)
- [qfmc](#qfmc)

## RAM gate

`RAM_GATE_FLOOR_GIB` sets the minimum available RAM after accounting for live leases and the new request (default 6 GiB). The gate reads `SwapTotal` and `SwapFree` from `/proc/meminfo`. When swap usage is strictly above `RAM_GATE_MAX_SWAP_PCT` (default 80%), the gate adds `RAM_GATE_SWAP_FULL_EXTRA_GIB` (default 6 GiB) to the floor to compensate for reduced swap capacity. With defaults, a request then needs to leave at least 12 GiB of available RAM. At or below the threshold, or when swap capacity is zero or missing, the base floor applies. Refusals under the raised floor report the remaining RAM and the swap percentage. Run `just ram-gate status` to see swap usage, the threshold, `effective_floor_gib`, `swap_full_extra_gib`, and active leases.

## Must-act alerts

The following callers send William a Telegram message through `scripts/qf-alert.sh`. The helper also attempts speech through qf-voice, with spd-say as a fallback when qf-voice is unavailable. Set `QF_ALERT_VOICE=0` in the caller’s environment to silence speech while keeping Telegram. The default quiet window is 22:00–07:00 local time. The qf-voice repo’s README documents voice setup.

| Caller | Trigger | Silence the job |
| --- | --- | --- |
| `scripts/qf-drift-audit.sh` | A normal audit finds branch protection, runner, vendored gate or push mirror drift, or fails. Check and baseline-update modes suppress alerts. | Add `qf-drift-audit` to the off-switch file. |
| `scripts/qf-break-glass-audit.sh` | Newly flagged merges with a protected file, missing successful status at merge time, or saved break-glass record. Audit failures also alert, including failures during seeding. | Add `qf-break-glass-audit` for normal runs. Avoid seeding while silenced. |
| `scripts/qf_rate_limits.py` | L2: a backend’s trailing streak reaches five consecutive status errors. L4: zero events (blocked plus allowed) for a guard in the last seven days, when its median over the four weeks before is at least ten (the guard has gone silent). Pages are deduplicated by ISO week, limit and name after a successful send. Corrupt feeds also alert during normal runs. | Add `qf-rate-limits`. |
| `scripts/qf_weekly_digest.py` | An explicitly requested summary send for a week without a sent marker, or a forced resend. The installed line writes reports only. | Add `qf-weekly-digest`, or omit the send options to keep reports. |

A Claude session can also call the helper directly with alert text. There is no off-switch tag for direct calls. Stop invoking it to silence those Telegram messages.

## qf-alert

### Runbook

#### Get inputs

Have Bash, awk, `/usr/bin/python3`, `/usr/bin/curl`, and access to Telegram. The helper reads `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` from the checkout’s .env. For speech, make qf-voice or spd-say available on the executable search path along with timeout.

#### Install

Nothing to install; run: `bash scripts/qf-alert.sh "<text>"`.

#### Configure

Supply one nonempty message. There are no flags. Text beyond 4000 characters is replaced by an ellipsis after the first 4000. In .env, use one key=value assignment per line. The last assignment wins, with optional export prefix and matching quotes. Both credential keys are required and have no default.

- `QF_ALERT_VOICE` defaults to unset. Use 0 to mute or 1 to enable speech in test mode.
- `QF_ALERT_QUIET` defaults to `22-07`. Use an hour range with an exclusive end, or `off` or an empty value to disable quiet hours. Invalid ranges fall back to the default.
- `QF_ALERT_HOUR` defaults to the current local hour and overrides the quiet-hours clock.
- `QF_ALERT_ROOT` defaults to the checkout. Setting it enables test mode, which looks up curl on the executable search path and defaults to silent. The path must be below `TMPDIR`, which defaults to `/tmp`.
- The internal Python call reads `QF_CHAT` and `QF_TEXT` from the environment the wrapper supplies. There are no caller defaults for these internal values.

#### Verify

Run `bash scripts/qf-alert.sh "<text>"` with a test message William expects. HTTP 200 prints `SENT` and exits 0. Delivery or setup failures print `FAIL: $1` with the reason substituted and exit 1. Invalid usage exits 2.

#### Undo

Stop calling the helper. There is no cron or feature tag. Nothing installed; delete `state/qf-alert.log` if you want. This discards the delivery history and leaves already sent messages in Telegram.

## Weekly digest

### Runbook

#### Get inputs

Have Python 3 and crontab for scheduling. The report uses `state/hook-blocks.log`, `state/delegate.jsonl` and supported archives, `~/.claude/state/workaround-scan.jsonl`, `~/.claude/projects`, saved break-glass records and the latest rate-limit report. The checkout supplies the optional workaround sequence, sudo handoff and meta-question report scripts. Missing inputs are marked `N/A (no data)`. For optional delivery, set up qf-alert first.

#### Install

Run `python3 scripts/qf_weekly_digest.py --print-cron` to print the resolved line and `python3 scripts/qf_weekly_digest.py --install-cron` to add it.

```cron
7 6 * * 1 PATH=/usr/local/bin:/usr/bin:/bin python3 {script} >> {log} 2>&1 # qf-weekly-digest
```

Here `{script}` is the absolute path to `scripts/qf_weekly_digest.py` and `{log}` is the absolute path to `state/qf-weekly-digest.log`. Ensure the state directory exists for cron’s redirection.

#### Configure

- **Off switch:** add the line `qf-weekly-digest` to `state/disabled-features` (one tag per line, in this checkout). It stops building and sending the digest; `--print-cron` and `--install-cron` still run.
- `--week` takes `YYYY-Www` and defaults to the preceding complete local ISO week.
- `--root` defaults to the script’s checkout. `--home` defaults to the current user’s home. `--out-dir` defaults to `state/qf-weekly-digest` under the selected checkout.
- `--send` sends once per week. `--force-send` sends even with a marker. Both default to false.
- `--print-cron` and `--install-cron` are mutually exclusive and default to false.
- `QF_DIGEST_ALERT` defaults to the checkout’s `scripts/qf-alert.sh`. It is the executable used for delivery.

The selected home is passed as `HOME` to child report and alert commands. There is no tool-specific config file. The off-switch file format is below.

#### Verify

Run `python3 scripts/qf_weekly_digest.py`. It prints the absolute path to the week’s Markdown file and writes it and latest.md. A successful send also prints `SENT` through the default sender. Exit 0 means success, already sent or switched off. Exit 1 means generation, cron or delivery failed. Argument errors exit 2. Cron install prints `cron line already present` or `cron line added: {line}`.

#### Undo

Add `qf-weekly-digest` to the off-switch file. Remove the entry with `crontab -l | grep -v '# qf-weekly-digest' | crontab -`. Delete the generated Markdown and cron log if you no longer need them. Keep `~/.local/state/quality-framework/digest-sent.txt` to preserve send deduplication. Delete .send.lock only with the job stopped and no send in progress.

## Public mirror push

`scripts/public_mirror_push.sh` pushes only `main` (Gitea's, from `origin/main` after a fetch) and tags to the
public GitHub repo over HTTPS, with gh as the credential for that command only. Fast-forward only: it never
force-pushes, never deletes and never pushes another branch. If GitHub's main isn't an ancestor of Gitea's, it
refuses, logs and alerts. It replaces Gitea's push mirror, which pushed every branch.

### Runbook

#### Get inputs

- The public address, first entry of `config/qf-public-mirrors.txt` (host/owner/repo); the script pushes to
  `https://<address>.git`. The `github` remote and global git config aren't used or changed.
- gh logged in on this host with `repo` scope: `gh auth status`. The script passes
  `-c credential.helper= -c 'credential.helper=!gh auth git-credential'` to each git command, so only these
  commands use gh's token. The cron needs gh's config in `HOME` (`~/.config/gh`), which bill's crontab has.
  On 2026-12-14 the host's ssh key was refused by GitHub, so ssh isn't used. Fallback: a write-enabled deploy
  key, with `PUBLIC_MIRROR_URL` set to the ssh URL and `PUBLIC_MIRROR_CRED_HELPER` empty. Never a CI secret:
  PR head workflows can read CI secrets.

#### Install

- After merge, the post-merge hook starts it in the background on every pull that lands in the main checkout.
- The daily backstop: `bash scripts/public_mirror_push.sh --print-cron`, check the line, then
  `bash scripts/public_mirror_push.sh --install-cron`. The line it installs:
  `23 4 * * * cd <checkout> && timeout 300 bash scripts/public_mirror_push.sh >> state/public-mirror.log 2>&1 # qf-public-mirror-push`

#### Configure

- `PUBLIC_MIRROR_URL` overrides the URL built from the config; `PUBLIC_MIRROR_CRED_HELPER` the per-command
  credential helper (default `!gh auth git-credential`); `PUBLIC_MIRROR_LOG` defaults to
  `state/public-mirror.log`; `PUBLIC_MIRROR_ALERT` to `bash scripts/qf-alert.sh`; `PUBLIC_MIRROR_ROOT` to the
  checkout.
- Off switch: the line `public-mirror-push` in `state/disabled-features` stops the plain run.
- `GIT_TERMINAL_PROMPT=0`, so missing credentials fail fast instead of prompting.

#### Verify

- `bash scripts/public_mirror_push.sh --check` proves push rights without pushing
  (`gh api repos/<owner>/<repo> --jq .permissions.push` must say `true`; prints `push rights: yes`), then
  prints `would push main …` or `main up to date`. It pushes nothing and sends no alert. Exit 1 means a refusal or an unreachable remote; read `state/public-mirror.log`.
- By hand: `git -c credential.helper= ls-remote --heads https://github.com/<owner>/<repo>.git` shows only the
  main head. The nightly drift audit checks the same thing.

#### Cutover (manager, once this PR has merged)

1. Check auth: `bash scripts/public_mirror_push.sh --check` prints `push rights: yes` and exits 0.
2. Delete the Gitea push mirror: `GET /api/v1/repos/bill/Uncle-J-s-Refinery/push_mirrors` to read its
   `remote_name`, then `DELETE /api/v1/repos/bill/Uncle-J-s-Refinery/push_mirrors/<remote_name>`. Confirm the
   GET returns `[]`.
3. Run the push once: `bash scripts/public_mirror_push.sh`; it should log `pushed main` or `main up to date`.
4. List the stray heads and write the list to the run log before deleting anything. With
   `URL=https://github.com/<owner>/<repo>.git`:
   `git ls-remote --heads "$URL" | awk '{print $2}' | sed 's#refs/heads/##' | grep -vx main > /tmp/stray-heads.txt`,
   then `wc -l /tmp/stray-heads.txt` and copy the list into `review/run.log`. Gitea keeps every branch, so
   nothing is lost.
5. Delete them in batches of 20:
   `xargs -n 20 git -c credential.helper= -c 'credential.helper=!gh auth git-credential' push "$URL" --delete < /tmp/stray-heads.txt`.
6. Confirm `git ls-remote --heads "$URL"` shows only the main head, and the next
   `bash scripts/qf-drift-audit.sh --check` has no `public mirror … non-main head(s)` line.

#### Undo

Re-add the Gitea push mirror: repo Settings > Repository > Mirror Settings > Push Mirror, the GitHub https URL
and a GitHub token, "sync when commits are pushed" on (or `POST /api/v1/repos/bill/Uncle-J-s-Refinery/push_mirrors`).
Then turn off the script: add `public-mirror-push` to `state/disabled-features` and remove the cron line
(`crontab -e`, the line ending `# qf-public-mirror-push`). Deleted GitHub heads come back at the mirror's next
sync, because Gitea kept them.

## Drift audit

### Runbook

#### Get inputs

Have Bash, Python 3, flock and crontab. The audit reads Gitea branch protections and runner inventory. Supply a Gitea token in `GITEA_TOKEN` or configure the Git credential helper for the audit URL (`https://gitea.home.arpa` by default). The default inventory requires Docker and sqlite3 in the gitea container, with read access to `/data/gitea/gitea.db`. Set up qf-alert for drift and failure notifications. The wrapper runs `scripts/qf_drift_audit.py`.

#### Install

From an approved live state, run `bash scripts/qf-drift-audit.sh --update-baseline`. Use `bash scripts/qf-drift-audit.sh --print-cron` to see the resolved line and `bash scripts/qf-drift-audit.sh --install-cron` to add it.

```cron
30 5 * * * PATH=/usr/local/bin:/usr/bin:/bin bash <checkout>/scripts/qf-drift-audit.sh >> <checkout>/state/qf-drift-audit.log 2>&1 # qf-drift-audit
```

#### Configure

- **Off switch:** add the line `qf-drift-audit` to `state/disabled-features` (one tag per line, in this checkout). It stops only the plain run (no arguments, which is what cron runs); any run with an argument, such as `--check` or `--update-baseline`, still runs.
- With no option the wrapper audits and can notify. `--check` audits without notification and still logs. `--update-baseline` saves current branch rules and inventory without notification. `--print-cron` and `--install-cron` print or install the job. `-h` and `--help` print usage. Only one wrapper option is accepted. The Python entry point accepts the two audit options, both defaulting to false.
- `QF_DRIFT_AUDIT_ROOT` defaults to the wrapper’s checkout and sets its script and cron paths. `QF_DRIFT_STATE` defaults to `~/.local/state/quality-framework` under the current `HOME` and holds the baseline and lock.
- `QF_DRIFT_ALERT` defaults to Bash invoking `scripts/qf-alert.sh` in that checkout. An override is split on whitespace into a command and arguments.
- `GITEA_TOKEN` is read from the environment. The wrapper uses the password from `git credential fill` only when the variable is unset, with `GIT_TERMINAL_PROMPT` set to 0. The Python script alone defaults to an empty token and fails.
- `QF_DRIFT_GITEA` defaults to `https://gitea.home.arpa` for API reads, and the wrapper credential lookup uses the same URL's protocol and host. `QF_DRIFT_OWNER` defaults to `bill`.
- `QF_DRIFT_RUNNERS_CMD` defaults to the Docker command in the source, which queries the non-deleted action runners in the read-only database. An override is shell-split, runs without the token and supplies inventory as one row per line.
- `QF_DRIFT_REPOS` defaults to reading `config/qf-drift-repos.txt`. An override is a comma-separated repo list. The file uses one bare repo name per line, strips inline comments after # and ignores blank lines. Empty or unreadable config falls back to Uncle-J-s-Refinery and spore.
- List one owner/name per line in `config/qf-drift-mirrors.txt` to check push mirrors. The token needs admin read on each listed repo. An empty or comment-only list skips the check.
- The audit compares live push mirrors with `.quality/mirrors.txt` on `main`. A missing file means no expected mirrors. Use one address per line. Blank lines and `#` comments (including trailing comments) are ignored. Only the host is lowercased. The comparison strips the scheme, credentials, trailing slash and `.git`.
- **Drift is must-act (f27).** The plain run marks each finding that wasn't in the previous plain run with `NEW: `
  and sends one alert per new finding (at most 10, then one "N more new findings" alert). If drift persists with
  nothing new, it sends one "DRIFT persists: N finding(s)" alert every night until it's cleared. It remembers the
  last run's findings in `~/.local/state/quality-framework/alerted-findings.txt` (the `QF_DRIFT_STATE` folder). An OK run deletes that file, so a finding
  that comes back alerts again. `--check` and `--update-baseline` don't read or write it. If the file can't be
  written, every finding counts as new. To clear a finding: tie it to the PR or decision that caused it (record that
  in LOG.md), then fix the live setting, or, for protection and runner findings that were intended, run
  `--update-baseline`. Vendored-gate and mirror findings aren't baselined; fix them at the source.
- `config/qf-drift-vendored.txt` lists the governed route B gate copies (spore). The two canaries are named there in
  a comment and left out on purpose: qf-restore-canary's gate is a stub by design, and qf-at7b-canary is a finished test.
- **Re-vendoring gates into a consumer (spore):** take each file from Refinery main by blob id (`git update-index
  --cacheinfo`, then `git checkout --`), so the bytes are identical, and compare the whole `git ls-tree` of the
  gate folder afterwards. Route B judges a PR with the BASE copy of the consumer's gate folder, so a fix to a gate can't pass
  its own PR when the old gate flags the files it judges. Vendor the gate fix alone first, and once it's on main,
  vendor the rest (spore #60, then #59, 12-12). **Never create a waiver with the shared `bill` token:** a waiver
  needs a review APPROVED by the `bill` account on the PR head, and agents share that token, so an agent approval
  would be a forged William approval. A waiver also covers the whole check, not single lines.
- **Risk register (q81).** The audit reads the private register `review/quality-framework/RISK-REGISTER.md`
  in this checkout (`QF_DRIFT_RISK_REGISTER` overrides the path; the format is in `docs/RISK-REGISTER.md`). The
  rows describe attack surface, so they stay in gitignored `review/`, never in the tracked tree. It reports a
  row whose review date has passed (`risk register: R3 review overdue since …`), a row it can't read, and a
  missing or empty register. "risk register missing" is expected on a host without `review/`.
  Findings name the row id and dates, never the risk text. To clear an overdue row by hand: read its source
  again, then either set a new "Review by" date (and add `reviewed YYYY-MM-DD` to "Why accepted") or delete
  the row because the risk is fixed, and say which in LOG.md. Rerun `--check`. A baseline update doesn't
  clear these.
- **Public mirror heads (q87).** For each address in `config/qf-public-mirrors.txt` (host/owner/repo, listed
  directly so the check works with no Gitea mirror), the audit runs an anonymous `git ls-remote --heads` (no
  credential helper, no prompt). Since the cutover, `scripts/public_mirror_push.sh` pushes main and tags
  (see "Public mirror push"). Any head other than `main`/`master` is a finding:
  `public mirror github.com/<owner>/<repo> has N non-main head(s): …`. A mirror it can't read (private, or
  GitHub down) is an info line, not drift. Check by hand:
  `git -c credential.helper= ls-remote --heads https://github.com/<owner>/<repo>.git`.
  Gitea's push mirror pushes every branch with `--mirror` and has no branch filter (Gitea issue #40239), so
  the Refinery moved to `scripts/public_mirror_push.sh` (manager decision, 2026-12-14). To clear the finding,
  run the cutover in "Public mirror push".
- To clear mirror drift, verify the intended destinations. Use break-glass to correct the protected `.quality/mirrors.txt` file or remove an unexpected mirror or add a missing one in Gitea. Rerun `--check`. Updating the baseline does not clear mirror drift.

#### Verify

Run `bash scripts/qf-drift-audit.sh --check`. A clean comparison prints `no drift` and exits 0. A baseline update prints `saved {path.relative_to(baseline)}` for each snapshot. Exit 1 is drift or failure. Exit 2 is usage. A normal run also returns 0 if switched off or the lock is held.
`python3 -m pytest -q tests/test_qf_drift_audit.py` covers the new-finding alerts: one alert per new finding, the
nightly persists alert, the 10-alert cap, recurrence after an OK run, and alert-all when the state can't be written.

#### Undo

Add `qf-drift-audit` to the off-switch file and run `crontab -l | grep -v '# qf-drift-audit' | crontab -`. Keep the approved drift-baseline directory to resume comparisons, or restore an earlier copy to undo a baseline update. Removing it requires seeding again. The cron log and drift-audit.lock can be removed with the job stopped and idle. Deleting `~/.local/state/quality-framework/alerted-findings.txt` only makes every current finding alert once more. The audit only reads live Gitea settings.

## Break-glass merge

### Runbook

#### Get inputs

William needs Python 3, Git with a working credential helper, and access to the Gitea API with permission to edit the base branch rule and merge. Have the open PR number, owner/repo and a reason. Coordinate with anyone else merging. The script refuses a failed required check. [Break-glass procedure](quality-framework/BREAK-GLASS.md)

#### Install

There is no installer or schedule. Run `python3 docs/quality-framework/break_glass.py bill/<repo> <pr-number> "<reason>"` after previewing. It saves the rule, posts a break-glass commit status, temporarily relaxes required statuses and protected file patterns, attempts the merge and restores and verifies the rule.

#### Configure

Positionals are repo, positive PR number and reason, all required. `--head SHA` refuses unless the PR head is exactly that commit (rc 2, nothing changed). The merge always sends `head_commit_id` for the head it read, so a push after that read gets 409 "head out of date" and rc 1, with protection restored. Only one run per repo goes at a time: a per-repo lock under `~/.local/state/quality-framework/` is held from the rule read to the restore. A second run waits up to `QF_BREAK_GLASS_LOCK_WAIT` seconds (default 600), then refuses with rc 2. `--dry-run` defaults to false and saves the rule snapshot while previewing API writes. `GITEA_URL` defaults to `https://gitea.home.arpa` and selects both the API and Git credential lookup. The token is the password returned by `git credential fill`. There is no tool-specific config file.

#### Verify

Run `python3 docs/quality-framework/break_glass.py --dry-run bill/<repo> <pr-number> "<reason>"`. It prints the snapshot path and `DRY RUN - would send:` plus the planned writes, with exit 0. A verified restoration in a live run prints `RESTORED OK` on stderr. Exit 0 means merged and restored, 1 means merge unconfirmed or unsuccessful with the rule restored, 2 means usage or an early refusal/failure, and 3 means restoration failed.

#### Undo

There is no feature tag, cron or automatic merge undo. On exit 3, restore the base-branch rule in Gitea’s Settings → Branches using the saved JSON and verify the fields before further merges. To undo an already merged change, open a revert PR against the base branch and merge it under normal protection. Preserve the snapshots in `~/.local/state/quality-framework/break-glass` and `~/.local/state/quality-framework/break-glass.log` for recovery and audit. Deleting snapshots can remove audit evidence. The commit status stays on the forge.

## Break-glass audit

### Runbook

#### Get inputs

Have Bash, Python 3, Git, flock, crontab and date with relative-day support. Provide Gitea API read access for PRs, protections, files and statuses. Supply `GITEA_TOKEN` or configure the Git credential helper for the audit server. Keep the merge snapshots available for local audit evidence. Set up qf-alert for notifications.

#### Install

Run `bash scripts/qf-break-glass-audit.sh --install-cron`. To mark existing flags as seen, run `bash scripts/qf-break-glass-audit.sh --seed` once. There is no print-cron option.

The nightly audit repo list lives in `config/qf-audit-repos.txt`.

```cron
40 5 * * * PATH=/usr/local/bin:/usr/bin:/bin bash <checkout>/scripts/qf-break-glass-audit.sh >> <checkout>/state/qf-break-glass-audit.log 2>&1 # qf-break-glass-audit
```

Ensure the checkout state directory exists for the redirection.

#### Configure

- **Off switch:** add the line `qf-break-glass-audit` to `state/disabled-features` (one tag per line, in this checkout). It stops the audit; `--seed` and `--install-cron` still run.
- Wrapper options `--seed` and `--install-cron` default to off. With neither, audit and alert. Python options `--owner`, `--repos` (comma-separated) and `--since` (ISO date, UTC midnight) are required. `--records` defaults to `~/.local/state/quality-framework/break-glass`. `--json` defaults to unset and writes findings to the selected path when given.
- `QF_BREAK_GLASS_AUDIT_ROOT` defaults to the wrapper’s checkout. `QF_AUDIT_REPOS` defaults to `Uncle-J-s-Refinery,spore`. The wrapper fixes the owner at `bill`.
- `QF_AUDIT_DAYS` defaults to 14, with one to three digits accepted. `QF_AUDIT_GITEA` defaults to `https://gitea.home.arpa`; the wrapper looks the token up under that URL's protocol and host and exports this as `GITEA_URL` for the Python API client. For a direct Python run, the client also defaults to that URL and requires a nonempty environment token.
- `GITEA_TOKEN` defaults to the Git credential helper’s password if unset or empty. The helper invocation sets `GIT_TERMINAL_PROMPT` to 0.
- `QF_AUDIT_STATE` defaults to `~/.local/state/quality-framework` under `HOME`. The wrapper stores its lock and break-glass-audit-seen.txt there. The seen list stores one owner/repo#pr key per line.
- `QF_AUDIT_CMD` defaults to `python3 -E -s <checkout>/docs/quality-framework/break_glass_audit.py`. `QF_AUDIT_ALERT` defaults to Bash invoking the checkout’s `scripts/qf-alert.sh`. Both overrides are test seams.
- There is no separate config file.

#### Verify

Run `bash scripts/qf-break-glass-audit.sh` after seeding. With no new findings the expected output is `$(ts) OK no new flags ($(tail -n1 "$work/out.txt"))`, with the final Python line in the form `{len(flagged)} flagged PR(s)`. Newly alerted findings print `$(ts) ALERTED $count: $(tr '\n' ' ' < "$work/new.txt")`. Wrapper exits are 0 for success or a skip, 1 for audit or delivery failure, and 2 for usage or invalid days. For a report without notifying, set the API credential in the environment and run `python3 docs/quality-framework/break_glass_audit.py --owner bill --repos Uncle-J-s-Refinery,spore --since "<YYYY-MM-DD>"` with your start date. The direct Python audit exits 0 even with findings and 2 on audit or usage errors.

#### Undo

Add `qf-break-glass-audit` to the off-switch file and run `crontab -l | grep -v '# qf-break-glass-audit' | crontab -`. Keep the seen list to avoid repeats. Removing it makes current flags eligible again. The cron log and break-glass-audit.lock may be removed after stopping the job and letting any active run finish. The tool makes no changes to Gitea.

## Rate limits

### Runbook

#### Get inputs

Have Python 3, crontab for scheduling and qf-alert for paging. The inputs are `state/delegate.jsonl`, `state/hook-blocks.log`, their supported rotation archives, and `state/self-check-outcomes.jsonl`. Missing data can be reported without a threshold decision.

#### Install

Run `python3 scripts/qf_rate_limits.py --print-cron` to see the resolved line and `python3 scripts/qf_rate_limits.py --install-cron` to install it.

```cron
20 6 * * * PATH=/usr/local/bin:/usr/bin:/bin python3 {script} >> {log} 2>&1 # qf-rate-limits
```

The fields resolve to the absolute paths for `scripts/qf_rate_limits.py` and `state/qf-rate-limits.log`. Ensure the state directory exists first.

#### Configure

- **Off switch:** add the line `qf-rate-limits` to `state/disabled-features` (one tag per line, in this checkout). It stops the evaluation and paging; `--check`, `--print-cron` and `--install-cron` still run.
- `--check` prints threshold assessments without recording or paging. `--print-cron` prints and `--install-cron` installs. All three default to false and are mutually exclusive.
- `QF_RL_ROOT` defaults to the script’s checkout. `QF_RL_HOME` defaults to the user’s home and is passed to the sender. `QF_RL_NOW` defaults to the current Unix time and overrides the evaluation clock.
- `QF_RL_ALERT` defaults to the checkout’s `scripts/qf-alert.sh` and selects the sender executable.
- Thresholds are in code. There is no threshold config file. The presence of `state/self-check-classifier-validated` marks the L5 classifier validated. L1, L3 and L5 write backlog items. L2 and L4 page.

#### Verify

Run `python3 scripts/qf_rate_limits.py --check`. The table begins with `| Limit | Name | Counts | Crossed |`. Delivery on a normal run prints `SENT` or `FAIL alert`. Exit 0 means evaluation succeeded or the normal run was switched off. Exit 1 means feed, runtime, install or delivery failure. Usage errors exit 2.

#### Undo

Add `qf-rate-limits` to the off-switch file and run `crontab -l | grep -v '# qf-rate-limits' | crontab -`. The output directory `state/qf-rate-limits` contains latest.json and .run.lock and can be removed when idle. This clears the digest’s latest rate-limit input. Keep `state/qf-rate-limits-sent.txt` and `state/qf-rate-limits-backlog.md` to preserve deduplication and review history. The cron log is disposable if you no longer need it.

## State rotation

### Runbook

#### Get inputs

Have Python 3, filesystem write access to the configured logs and directories, and crontab for scheduling. Review `config/state-rotation.txt` and preview before enabling deletion.

#### Install

Run `python3 scripts/rotate_state.py --print-cron` and `python3 scripts/rotate_state.py --install-cron`. Ensure the state directory exists for the log redirect.

```cron
50 4 * * * PATH=/usr/local/bin:/usr/bin:/bin python3 {script} >> {log} 2>&1 # qf-state-rotation
```

The fields expand to the absolute paths for `scripts/rotate_state.py` and `state/qf-state-rotation.log`.

#### Configure

- **Off switch:** add the line `qf-state-rotation` to `state/disabled-features` (one tag per line, in this checkout). It stops rotation; `--check`, `--print-cron` and `--install-cron` still run.
- `--check` previews changes, `--print-cron` prints the line and `--install-cron` installs or updates it. All three default to false and are mutually exclusive.
- `QF_ROT_ROOT` defaults to the checkout. `QF_ROT_HOME` defaults to the user’s home and resolves home-relative rules. `QF_ROT_CONFIG` defaults to `config/state-rotation.txt` under the selected root.
- The config accepts `file|jsonl <path> <size> <keep>` or `dir <path> <days>d -`. Use one rule per line. Blank lines and comments starting at # are ignored. Paths are repo-relative, absolute or home-relative, and may use globs. Sizes are bytes with optional binary K or M suffix. Retention counts are integers. File rules gzip and truncate, JSONL rules rename and gzip, and directory rules delete old regular files directly inside the directory. Hook block and self-work feeds and their archives are protected.
- **Every jsonl feed is decided (q83).** Each `state/<name>.jsonl` the code names is either a `jsonl` rule or a
  comment line `# exempt <path>: <reason>` (never rotate, a window reader that reads only the live file, or not
  reviewed yet). `tests/test_state_jsonl_coverage.py` fails on a new unlisted feed. To move a feed from exempt to
  rotated: check that every reader reads the `.gz` archives (`offload_report.read_jsonl` does), then replace its
  exempt line with a rule. To read a rotated feed by hand: `zcat state/<name>.jsonl.*.gz; cat state/<name>.jsonl`.

#### Verify

Run `python3 scripts/rotate_state.py --check`. When work is due, it prints `would rotate {source} -> {archive}` or `would delete {path}`. If no work is due, success can be silent. Exit 0 means success or skip, 1 means a rotation, config or setup error, and 2 means argument error. Installation prints `cron line added: {line}`, `cron line updated: {line}` or `cron line already present`.

#### Undo

Add `qf-state-rotation` to the off-switch file and remove the schedule with `crontab -l | grep -v '# qf-state-rotation' | crontab -`. The cron log and `state/.rotate.lock` may be removed when idle. Preserve gzip archives if their history is needed. Recover truncated or renamed data from the archives and preserve any newer live data when restoring. Keep a leftover .rotating file until its contents are recovered. Pruned archives and expired files require a backup to restore. There is no automatic rollback.

## QF off switches

### Runbook

#### Get inputs

Have write access to the checkout’s state directory. Use the exact tag from the table.

#### Install

There is no installer or command-line entry point for `scripts/qf_switch.py`. Create or edit the per-host file `state/disabled-features`.

#### Configure

Put one tag on each line. Use bare tags with no indentation or inline comments so both the Python helper and the shell readers match them. The Python helper strips surrounding whitespace and treats a missing, unreadable or invalid UTF-8 file as enabled. It reads no environment variables and has no flags.

| Tag | Job or check it switches off |
| --- | --- |
| `qf-weekly-digest` | Weekly digest generation and sends |
| `qf-rate-limits` | Normal rate-limit recording and alerts |
| `qf-drift-audit` | Normal drift audit and alerts |
| `qf-state-rotation` | Live state rotation |
| `qf-break-glass-audit` | Normal break-glass audit and alerts |
| `uncle-j-ci-red-alert` | Live CI red alert |
| `host-report` | Host report |
| `recall-bench` | Post-upgrade recall bench in auto-maintain and the nightly venv sync |
| `dreaming` | Nightly dreaming and its health/verify expectations |
| `session-stats` | Healthcheck’s session-stats check and cron expectation |
| `healthcheck-notify` | Healthcheck’s notification cron expectation |
| `clean-room-wall` | Healthcheck’s clean-room wall check |
| `uncle-j-venv-sync` | Nightly install of the merged `uv.lock` |
| `uncle-j-jcodemunch-reindex` | Code index refresh |
| `uncle-j-auto-maintain` | Live auto-maintenance |
| `uncle-j-jdocmunch-reindex` | Document index refresh |
| `uncle-j-healthcheck-notify` | Healthcheck notification job |
| `uncle-j-agy-scratch-clean` | Live AGY scratch cleanup |
| `uncle-j-gpu-watch` | GPU watch in cron mode |
| `uncle-j-memweave-sync` | Memweave sync |
| `uncle-j-repo-scout` | Live repo scout run |
| `uncle-j-session-stats` | Session stats in cron mode |
| `uncle-j-stack-alerts-send` | Stack alert sender |
| `uncle-j-stack-alerts-poll` | Stack alert poller |
| `uncle-j-telegram-gateway` | Telegram gateway polling |
| `uncle-j-cron-catchup` | Rerun of missed jobs at boot |
| `uncle-j-wheelhouse` | Weekly offline copies, in cron mode |
| `uncle-j-focus-check` | Weekly scoreboard to Telegram |
| `public-mirror-push` | Push to the public mirror (plain run) |
| `dream-pull` | Nightly pull of dream results |

Cron catch-up also checks each eligible job’s parsed name against the file. A preceding marker comment takes precedence, followed by a trailing marker, then the first 60 characters of the command.

#### Verify

For a tag already set, run the corresponding normal command from its runbook. For example, with `host-report` present, `python3 scripts/host_report.py` prints `switched off by state/disabled-features (host-report)` and exits 0. The Python helper itself returns a Boolean and has no CLI success message or exit-code contract.

#### Undo

Delete the relevant line to re-enable that job. Deleting the whole file re-enables every tag. The helper creates no files and the switches leave scheduled entries in place.

## Guard off switches

### Runbook

#### Get inputs

Use Claude Code 2.1.295 or newer. Run `scripts/hooks_fail_closed.py` from the checkout root with Python 3. It defaults to `~/.claude/settings.json`. Use `--settings PATH` for a different settings file.

#### Install

The reliability installer configures guards after wiring its hooks. The dcup guard is a port-registry check, not a safety guard, and stays fail-open. Run the helper to configure the guards already registered on a host.

```sh
python3 scripts/hooks_fail_closed.py --apply
```

Restart Claude Code to load the settings. If a guard can't start because of a syntax error or a missing interpreter, Claude Code blocks its tool calls. The off switch is the way to let those calls proceed while you repair the guard.

#### Configure

Replace `<guard>` with a guard name. The supported names are `surface-write-guard`, `pretool-guard`, `token-guard`, `credential-guard`, `edit-surface-guard`, `session-edit-guard`, `push-guard`, `delete-guard`, `publish-guard`, `preflight-gate`, or `pipe-to-shell-guard`.

Turn a guard off from your shell.

```sh
mkdir -p ~/.config/uj-guards/disabled && touch ~/.config/uj-guards/disabled/<guard>
```

Remove the switch file to turn the guard back on.

```sh
rm ~/.config/uj-guards/disabled/<guard>
```

The switch takes effect on the next hook invocation. The wrapper starts with `[ -f "$HOME/.config/uj-guards/disabled/<guard>" ] && exit 0;` and bypasses the guard only for a regular file. Session start warns about each active switch and flags switch files modified since the previous check.

**Known limits.** Hook-level checks can't stop an interpreter (Python, Node, or Perl) or a glob or variable path from creating a switch file. Session start detects the file on the next check.

- The `uj-guards` text veto can block harmless reads that mention it as a fail-safe false positive.
- The compare-and-swap leaves a small window between the hash check and the rename. It assumes one cooperating writer and uses no lock.
- `UJ_GUARDS_SWITCH_DIR_TEST` is for tests only. Session start warns when it is set.
- Coverage counts entries per guard name across all matchers.

#### Verify

```sh
python3 scripts/hooks_fail_closed.py --check
```

The check prints the number of matching entries and fail-closed entries for each guard. It fails if a guard is missing, has fewer entries than the last apply recorded, or has an entry that needs an update.

#### Undo

Keep the `<settings>.fail-closed-history.jsonl` file next to the settings. Undo restores entries that still match what the helper wrote and reports entries it skips. A full undo archives the history with an `.undone` suffix.

```sh
python3 scripts/hooks_fail_closed.py --undo
```

Restart Claude Code to load the restored hook settings.

## Cron catch-up

### Runbook

#### Get inputs

Have Bash, Python 3, crontab, Git for the auto-maintenance check, and nice and ionice for the scheduled command. The installer requires journalctl with a persistent journal and JSON boot listing (systemd 251 or newer). The runner needs two boots in the journal and a readable user crontab.

**As `agent` (q128):** no journal access is needed. It reads the boot time from `/proc/stat` (`btime`), the boot id from `/proc/sys/kernel/random/boot_id`, and its own per-boot heartbeat files. Inputs: agent's runner checkout, which has this script, and agent's crontab. William installs the two lines with `bash ~/qfq128` (check, apply and rollback).

#### Install

Run `bash features/cron-catchup/install.sh`. The helper writes a marker on its own line followed by the entry below. The installer expands the user’s home and checkout paths. There are no install-cron or print-cron options.

```cron
# uncle-j-cron-catchup
@reboot sleep 120 && PATH=<home>/.local/bin:/usr/local/bin:/usr/bin:/bin nice -n 10 ionice -c3 python3 <checkout>/scripts/cron_catchup.py >> <checkout>/state/cron-catchup.log 2>&1
```

**As `agent`:** `bash ~/qfq128 apply` adds these two exact lines to agent's crontab, with `<runner>` being agent's runner checkout and `<HOME>` agent's home:

```cron
@reboot sleep 300 && python3 <runner>/scripts/cron_catchup.py --gap-source heartbeat --heartbeat-dir <HOME>/.local/state/cron-catchup/heartbeat --state-dir <HOME>/.local/state/cron-catchup >> <HOME>/.local/state/cron-catchup.log 2>&1
*/5 * * * * python3 <runner>/scripts/cron_catchup.py --touch-heartbeat --heartbeat-dir <HOME>/.local/state/cron-catchup/heartbeat
```

#### Configure

`--dry-run` defaults to false and previews without replaying commands or recording the boot as caught up. The installer’s `--uninstall` defaults to off. The runner reads no individual environment variable or separate config file. The installer uses `HOME` for the cron executable search path and supplies no fallback. The crontab selects jobs with fixed numerical minutes and hours, wildcard day-of-month and month, and either wildcard or numerical weekdays. Each eligible job runs once for its latest due time inside the downtime gap, in due-time order. The off-switch file can exclude individual jobs. Auto-maintenance requires main and no tracked changes.

Agent mode options:
- `--gap-source heartbeat` (the default is `journal`).
- `--heartbeat-dir` (default `~/.local/state/cron-catchup/heartbeat`).
- `--state-dir`, which keeps the state and lock out of the runner checkout.
- `--touch-heartbeat`, for the `*/5` line.

In both modes, `runner-update` jobs run first. A job whose own lock is held (auto-maintain `state/uv-lock.lock`, scout `state/scout-run.lock`) is skipped and logged. State is saved after every job, so a crashed run resumes without repeating finished jobs.

#### Verify

Run `python3 scripts/cron_catchup.py --dry-run`. It prints `[{stamp()}] down {start:%F %T} -> {end:%F %T}`, then `nothing missed` or rows such as `would run {job.name} (due {due:%F %H:%M})`. Successful install prints `    OK  Runs 2 min after each boot`. Runner exit 0 covers successful runs and previews, 1 covers replay failures or timeouts, and 2 covers argument errors. Journal or crontab errors can raise an exception and fail the run.

**As `agent`:** `python3 scripts/cron_catchup.py --gap-source heartbeat --heartbeat-dir ~/.local/state/cron-catchup/heartbeat --state-dir ~/.local/state/cron-catchup --dry-run`. It prints the gap, or `no heartbeat from an earlier boot`. After an overnight shutdown, `~agent/.local/state/cron-catchup.log` shows `down ... -> ...` and the replayed jobs.

#### Undo

Run `bash features/cron-catchup/install.sh --uninstall`. It removes both the marker and command and prints `    OK  Cron entry removed. state/cron-catchup.* are kept.` There is no dedicated off-switch tag for the boot entry. Delete the log and lock only when idle. Keep `state/cron-catchup.json` to preserve the boot marker, since deleting it allows another live invocation to replay jobs this boot. Undo any replayed job’s changes using that job’s own procedure.

**As `agent`:** `bash ~/qfq128 rollback` removes exactly the two lines. Keep `~/.local/state/cron-catchup/cron-catchup.json` for this boot's marker. The heartbeat directory can be deleted once the lines are gone.

## gitea_pr

**Merge rule.** Use `scripts/gitea_pr.py` (`merge` or `merge-when-ready`) for PR merges. Use `break_glass.py` for the documented break-glass procedure. `gitea_pr` checks CI, refuses stale or unmergeable PRs, and never re-sends a merge POST blindly. A direct `POST` to `/api/v1/repos/<owner>/<repo>/pulls/<n>/merge` or a merge through the web UI skips those checks.

The audit checks only PRs merged into `main` at or after `2026-12-07T00:00:00Z` for `raw_merge`. It flags merges without either marker line, `Merged-by: gitea_pr.py` or `Merged-by: break_glass.py`. Break-glass merges still receive their usual audit flags. The `raw_merge` flag serves as an honest-mistake detector and is not a control. Anyone can type a marker into a merge message, and a rebase or squash can carry the marker over.

To merge a PR by hand, run the following command.

```sh
python3 scripts/gitea_pr.py merge <n>
```

### Runbook

#### Get inputs

Have Python 3, Git, and a Gitea API token with access to the target repo and operation. The helper uses the environment token or the password from `git credential fill` for the resolved host. Use a checkout with an origin remote for URL/repo discovery or supply both explicitly. Opening a PR also needs the pushed head branch, a title and local Git history through the base ref.

#### Install

There is no installer. Run the subcommand for the operation, substituting your branch, title, PR number or commit SHA.

On dma64, sessions running as `bill` can't push. Commit in a worktree and run
`python3 $STACK_ROOT/scripts/agit_handoff.py --title T --body-file F --from <session>` there.
Add `--update <N>` for an open PR. The agent opens the PR and the QF manager relays its number.

To update a private repo's `origin/main` there, run `just private-fetch <checkout> [branch]`. It reads through the
Gitea container on the same machine, needs no login, and never moves your branch: it says how far behind you are and
prints the merge command. `PRIVATE_FETCH_CONTAINER`, `PRIVATE_FETCH_ROOT` and `PRIVATE_FETCH_USER` change the
container name, repository folder and container user.

```sh
# Open directly on other hosts only
python3 scripts/gitea_pr.py open --head "<branch>" --title "<title>" --body-file "<file.md>"
python3 scripts/gitea_pr.py wait-ci "<sha>"
python3 scripts/gitea_pr.py merge "<pr>"
python3 scripts/gitea_pr.py merge-when-ready "<pr>" "<pr>"
```

#### Configure

| Subcommand | Inputs and defaults |
| --- | --- |
| `open` | Required `--head` and `--title`, and exactly one of `--body-file` (file path) or `--body` (text): they're mutually exclusive and one is required. `--base` defaults to `main`. |
| `wait-ci` | Required SHA. `--interval` defaults to 30 seconds and `--deadline` to 2400 seconds. It prints the final state and exits 0 only on `success`; `failure`, `error`, `warning` and `DEADLINE` exit 1, so `wait-ci && merge` is safe. |
| `merge` | Required PR number. Allows a success or empty CI state. |
| `merge-when-ready` | One or more PR numbers. Waits for a mergeable PR with successful CI. `--interval` defaults to 30 seconds and `--deadline` to 3600 seconds. If a PR's CI is `failure`, `error` or `warning`, it prints `PR #N: CI <state>: <failed contexts>` and exits 1 at once, leaving that PR and any later ones unmerged (rerun the failed job, then run it again). |

`merge` and `merge-when-ready` accept `--no-ci` for repositories listed in `config/gitea-no-ci-repos.txt`. The helper checks the PR base and head for workflows and requires zero head statuses.

Known limit: a CI status that lands between the last status read and the merge POST can't be caught client-side; Gitea's merge endpoint has no atomic zero-status check.
The allowlist is matched on owner/name only, so a different forge reached through GITEA_URL or origin with the same owner/name would also pass.

All four accept `--repo`, defaulting to unset. It takes precedence over `GITEA_REPO`, which falls back to origin. `GITEA_URL` falls back to the URL derived from origin. `GITEA_TOKEN` falls back to the credential helper. `GITEA_TIMEOUT` defaults to 60 seconds per API request. `GITEA_REREAD_PAUSE` defaults to 5 seconds between recovery reads after a merge request gets no answer.

For `open`, the clean-machine gate checks changes against the local origin base ref. If installer, hook or settings files match the source’s gate patterns, the helper requires `.first-run-gate/report.json` with JSON fields `state` equal to `pass` and `git_head` equal to the full current HEAD. Produce this report with `python3 features/product-quality/first_run_gate.py .` (the clean-install gate, `just install-gate`, does not write it). `GITEA_PR_GATE_OVERRIDE` defaults to empty. A value of 1 permits opening without the matching pass and records the override in the PR body. The helper refuses empty and duplicate PRs.

**First-run gate in CI (q84).** The `first-run-gate` job in `.gitea/workflows/ci.yml` runs
`python3 features/product-quality/first_run_gate.py --here --json .` on every PR and main push. Jobs can't reach a
docker daemon, so `--here` treats the job's own fresh container as the clean machine: it extracts HEAD with
`git archive` into a temp dir and runs PRODUCT.md's install steps, core task and expectations there. It refuses
(exit 2, BLOCKED) unless `FIRST_RUN_GATE_THROWAWAY=1`, `CI=true` and `/.dockerenv` are all present, because the
install steps run as root on the current machine. Never set those on a workstation. The report warns
`image_differs`: the job image (mx-25) isn't the brief's image and already has python3, so this is weaker than
the docker gate, which stays the local check. To run the docker gate by hand: `python3
features/product-quality/first_run_gate.py .`. Undo: remove the job from `ci.yml` (a protected file, so by
break-glass).

The `open` runbook gate requires a Runbook section in the top-level README, a Markdown page under `docs/`, or a changed nested README. That section must name each new entry point, recipe, and scheduled command, or name the timer unit for an `OnCalendar=` schedule. Use a changed document for schedules with no identifiable command. Include Get inputs, Install, Configure, Verify, and Undo. Set `GITEA_PR_NO_RUNBOOK` to a reason to override this gate and record the reason in the PR body.

**Known limits.** The cron parser does not inspect commands inside `$(...)` in arguments, and command matching can distinguish `"$HOME"/x` from `$HOME/x` when quoting differs. The gate cannot see a cron line that a script echoes into `/etc/cron.d` at run time. Shebang scripts outside `scripts/`, `bin/`, and `features/*/` (for example, under `tools/`) do not count as executable entry points. Escaped backticks combined with HTML comments can confuse the Markdown parser. For the companion push hook, `jq` can return junk with exit status 0, and an stdin payload of `{}` supplies no `tool_input` for the hook to inspect.

#### Verify

Run `python3 scripts/gitea_pr.py wait-ci "<sha>"`. A successful CI state prints `success` from the returned state. This command prints any terminal state and exits 0, so check the state itself. A deadline prints `DEADLINE` and exits 1; `DEADLINE: no CI reported` means nothing has reported a check on that commit, as in a repo without workflows. Opening prints `opened PR #{number}`. A confirmed merge normally prints `merged PR #{pr}`. Exit 1 covers refusals, deadlines and handled API errors or unknown merge outcomes. Argument errors exit 2.

#### Undo

There is no feature tag, cron or close/revert subcommand. Close an unwanted open PR in Gitea. For an already merged change, use a revert PR. The helper leaves PR state on the forge. The first-run gate report belongs to the gate and removing it can make a subsequent open fail.

## Leak scan

### Runbook

#### Get inputs

Have Python 3 and Git. The scanner uses Git’s tracked file list, checks current working-tree content and imports patterns from the PR gate. It prints finding locations and pattern names without the matched values.

#### Install

Nothing to install; run: `python3 scripts/tracked_leak_scan.py`.

#### Configure

`--root` sets the checkout to scan and defaults to the script’s checkout. There are no environment settings. `config/leak-scan-allow.txt` uses exact repo-relative paths, one per line, with a reason after #. Blank lines and comment text are ignored. Keep exceptions limited to fixtures.

#### Verify

Run `python3 scripts/tracked_leak_scan.py`. The clean summary has the source format `leak scan: {scanned} tracked files scanned, {skipped} skipped (binary, over 2 MB or unreadable), {len(findings)} finding(s)`, with zero findings. Exit 0 is clean, 1 means findings and 2 means setup or argument error.

#### Undo

Nothing installed; delete any captured stdout if you want. The scanner writes no files and has no feature tag.

## Host report

### Runbook

#### Get inputs

The main PC needs a user crontab and noninteractive SSH access to each host. Each host needs Python 3, Git, access to origin and a checkout at `/opt/proj/Uncle-J-s-Refinery` supporting `--print --fetch`.

#### Install

Run these commands only on the main PC. Check the printed checkout and interpreter paths before installing. Installation replaces the marked host-report block in place, including older jobs. Both jobs run `--fetch --collect` and append to `state/host-report.log` daily at 03:17 and three minutes after reboot. Remove any obsolete host-report jobs on other hosts.

```sh
python3 scripts/host_report.py --print-cron
python3 scripts/host_report.py --install-cron
```

#### Configure

- List one SSH name per line in `config/hosts.txt`. Use `#` for comments. Names must match `[A-Za-z0-9][A-Za-z0-9.-]{0,62}`. Aliases share one file under the reported hostname.
- Add `host-report` to `state/disabled-features` to skip runs. Remove it before verifying.
- Use `--fetch` to refresh `origin/main` with a 20-second timeout and `--print` to inspect JSON without writing it. `HOST_REPORT_ROOT` overrides the default checkout root. The `just host-report` recipe passes flags through to the script.
- **Managed config drift (q82).** Each run hashes the entries in `config/host-managed-config.txt` (paths under
  `~`, and `crontab` for `crontab -l`) and compares them with this host's baseline,
  `state/host-config-baseline/<host>.json` (gitignored, 0600). The first run that writes creates the baseline
  (`"config_baseline": "created"`); `--print` never writes one. A changed, missing or newly unreadable entry is
  listed by name in `config_drift`. Healthcheck warns about these entries. Hashes stay local.
  On remote hosts, establish the baseline once by running the script locally without flags.
  After an intended change (install.sh, `refinery-doctor.sh --fix`, a cron install), run
  `python3 scripts/host_report.py --accept-config`. By hand: `sha256sum ~/.claude/CLAUDE.md ~/.claude/settings.json`
  and `crontab -l | sha256sum`, then compare the first 12 hex digits with the baseline file. To re-baseline from
  scratch, move the baseline file aside; the next run creates a new one.

#### Verify

Run `python3 scripts/host_report.py --fetch --collect` on the main PC. Check the summaries and `state/host-reports/<host>.json`. The collector saves its own report first, then requests remote reports in parallel with a 40-second timeout and a 64 KiB limit per host. A local report failure exits 1. Remote failures leave previous files intact and exit 0. Check the log for hosts that have never reported. Healthcheck warns when a saved report is over seven days old, more than five commits behind, dirty or has unpushed commits.

#### Undo

Use `crontab -e` on the main PC to remove the host-report block including both markers. Remove unwanted reports from `state/host-reports/`.

## Offline smoke

### Runbook

#### Get inputs

Have Python 3, Linux unshare with permission to create the namespace, and ip for bringing up its loopback interface. The check launches .venv/bin/jcodemunch-mcp and .venv/bin/jdocmunch-mcp, .venv-memweave/bin/python with `scripts/memweave/mw_mcp.py`, and .venv/bin/python with `scripts/ask_local/server.py`. ask_local uses an in-process stub on loopback and needs no model-service credential.

#### Install

Nothing to install; run: `python3 scripts/offline_smoke.py`.

#### Configure

- `--no-unshare` uses the existing namespace. `--namespace-child` is an internal child marker. Both default to false.
- `--timeout` defaults to 60 seconds per server and must be finite and positive. `--servers` defaults to all four and accepts comma-separated names `jcodemunch,jdocmunch,memweave,ask_local`. `--json` defaults to false and selects JSON output.
- The internal child reads `OFFLINE_SMOKE_INSIDE`, default unset, set to 1 by the launcher. The wrapper supplies the ask_local subprocess with `ASK_LOCAL_BACKEND` set to openai, `ASK_LOCAL_URL` set to the local stub URL, `ASK_LOCAL_MODEL` set to stub, `ASK_LOCAL_CONFIG` and `ASK_LOCAL_LOG` empty, and `ASK_LOCAL_TIMEOUT` set to 20. There is no smoke-test config file.

#### Verify

Run `python3 scripts/offline_smoke.py`. All four passing prints `OFFLINE SMOKE: pass (4/4)` using the source format `OFFLINE SMOKE: pass ({len(records)}/{len(records)})`. An unavailable stub bind can report a skip and still exit 0. Inspect the result rows and stderr signatures. The public exits are 0 for pass or skips, 1 for a completed check with failures and 2 for namespace/setup or argument failure. The namespace child uses 10 for completed checks with failures, which the launcher maps to 1.

#### Undo

Nothing installed; delete any captured report if you want. The wrapper cleans up its temporary subprocesses and writes no report file. There is no cron or feature tag.

## Recall bench

### Runbook

#### Get inputs

Have Python 3 and Git for seeding tracked code and docs. Scoring needs the jcodemunch code index, jdocmunch docs index or Memweave memory index for the selected target and their installed MCP server executables. Have the probe JSON and a corresponding baseline. Memory seeding needs the local memory corpus. Keep memory probes private.

#### Install

Nothing to install; run: `python3 scripts/recall_bench.py run --target code`. To generate probes, run `python3 scripts/recall_bench.py seed --target code`. Use the corresponding target for docs or memory. The docs-paraphrase and memory-paraphrase targets take existing written questions and have no seed mode.

#### Configure

- `seed` requires `--target` with code, docs or memory. `--n` defaults to 50, `--seed` to 20261205, and `--corpus` to `~/.uncle-j-memory/memory`. `--output` is an optional override for memory only and must be outside repositories.
- `run` accepts `--target` with code, docs, docs-paraphrase, memory or memory-paraphrase, and defaults to all five. `--k` defaults to 5. `--index-root` defaults to the main checkout resolved for the index. `--update-baseline` defaults to false and requires k=5. `--record-history` (all targets, k=5 only) appends the five scores to gitignored `state/recall-history.jsonl` and prints `history: recorded <date>`. The tracked `bench/recall-history.jsonl` is a historical record.
- `compare` reads the latest entries in `state/recall-history.jsonl`. It prints a one-line summary and exits 3 if any target drops more than `--max-drop` from the previous run (default 5 percentage points) or scores more than 10 percentage points below its pinned value in `bench/recall-baseline.json`. The pinned check works from the first recorded run and reports “below baseline.” Exit 0 means no regression was found, including when no history exists. Exit 2 means available history or baseline data could not be read or interpreted.
- After a stack upgrade, `scripts/auto-maintain.sh` runs `recall_bench.py run --record-history` right after re-indexing. It runs `compare` only after that invocation confirms an append. Set `RECALL_BENCH_TIMEOUT` to change the per-command limit in seconds (default 1800). Exit 124 logs “Recall bench timed out” and maintenance continues. A comparison regression logs a WARN and sends an HTML-escaped alert when Telegram is configured. Bench failures are non-fatal. In DRY_RUN it only logs “would run recall bench.” To disable it, add the line `recall-bench` to `state/disabled-features`.
- No environment settings are read by the benchmark. Probe files are bench/recall-probes-{target}.json for the code and docs targets and ~/.local/state/quality-framework/recall-probes-{target}.json for memory targets. Probe objects contain an ID, a phrase and expected paths. `bench/recall-baseline.json` maps targets to recall, probe count and date.

#### Verify

Run `python3 scripts/recall_bench.py run --target code`. The scorer prints `{target}: probes={count} hits={hits} recall@{args.k}={score:.2%}` and the missed IDs. Exit 0 means scoring passed or the requested baseline update succeeded. Exit 1 means recall dropped more than ten percentage points below baseline. Exit 2 covers missing baseline, handled scoring or seeding errors, and usage. A successful seed prints `{target}: seeded {len(probes)} of {args.n} requested probes`.

#### Undo

Nothing installed; delete generated memory probes if you want. Restore earlier copies of any probe or baseline JSON overwritten by seeding or a baseline update. The benchmark mutates no index. To stop the post-upgrade run, add `recall-bench` to `state/disabled-features`; to drop a recorded run, delete its line from `state/recall-history.jsonl`. By hand after an upgrade: `python3 scripts/recall_bench.py run --record-history`, then `python3 scripts/recall_bench.py compare`.

## Hook bench

### Runbook

#### Get inputs

Have Python 3, Bash for hook replay and Git to check an in-repo export destination. Use local Claude transcripts in `~/.claude/projects` and hooks from project and global Claude settings, or provide an existing bundle. Hook-specific commands may have additional dependencies. Exports and sample files can contain private transcript text or hook output.

#### Install

Nothing to install; run: `python3 scripts/hook_bench.py`.

#### Configure

- `--days` defaults to 7. `--max-events` defaults to 800 per hook, with 0 for all. `--samples` defaults to 3 per hook.
- `--hook NAME --against REF` compares one installed linked hook in Git and the working tree on a random sample of matching events (including events from `--from`, seed 0 via `--seed`, half the CPUs via `--jobs`) and exits 3 for differences or 1 for new errors.
- `--hook` filters by hook-name substring. `--skill` filters by skill name and suppresses hooks. `--event` selects PreToolUse, PostToolUse, UserPromptSubmit, Stop or SessionStart. All default to unset. Normal replay excludes SessionStart unless explicitly selected. With SessionStart the report also counts what each hook really printed, read from the transcripts, which covers the hooks that aren't replayed.
- `--samples-out` defaults to unset. Set it to an outside-repo file for private SessionStart sample JSONL.
- `--json` defaults to false. `--label` defaults to unset and accepts `KEY true|false [note...]`, appending the verdict to `bench/hook-labels.jsonl`.
- `--export` and `--from` default to unset and select a bundle destination or source. Use an ignored path or a directory outside the repo for exports. Export cannot be combined with an event filter or an input bundle. `--with-responses` defaults to false and includes PostToolUse events carrying tool output when exporting.
- There is no individual environment setting read by the benchmark. It supplies a temporary environment to replayed hooks.
- `config/hook-bench.json` is a JSON object. `post_tool_replay` lists allowed PostToolUse command substrings, `skip` lists command substrings to skip, `live_state` and `leaks_state` map command substrings to reasons to avoid replay, and `names` maps command patterns to display names.

#### Verify

Run `python3 scripts/hook_bench.py`. The text report begins `hook bench — last {days:g} days, transcripts in {PROJECTS}`. A label prints `labelled {a.label[0]} {a.label[1]}` and an export prints `exported {n_events} events, {n_hooks} hooks to {dest}`. Exit 0 means the invocation completed. Consult the report for hook errors. Argument errors exit 2.

#### Undo

Nothing installed; delete exported bundles, sample files or captured reports if you want. To undo an appended verdict, remove its entry from `bench/hook-labels.jsonl` or restore the earlier file. The temporary replay directory is cleaned up on completion. There is no cron or feature tag.

## Stack-alert upgrades

After Telegram approval, the poller validates each package name and requires a `git` source table for each package in `[tool.uv.sources]`. It refuses the entire upgrade if any package fails validation. It holds `<checkout>/state/uv-lock.lock` through the upgrade. If the lock stays busy for ten minutes, the poller reports it and keeps the approval for the next poll. If the approval cannot be saved, the poller sends a failure notice and stops the upgrade.

- **STACK_ALERTS_WORK_DIR** selects the checkout to upgrade. It defaults to the Refinery checkout and must be an absolute path to an existing directory containing `pyproject.toml`. Both uv commands target that checkout explicitly.
- **STACK_ALERTS_PR_MODE** defaults to 0, which locks and syncs locally with `uv sync --inexact`. Keep `--inexact`: a plain sync removes langfuse, which is in the lock's optional group `tracing`. Set it to 1 to lock and open or update the lockfile PR while leaving the venv alone.
- **Sync only on a live stack you own.** With STACK_ALERTS_PR_MODE=0 the poller syncs only when STACK_ALERTS_WORK_DIR and its `.venv` are both owned by the user running it. Otherwise it refuses with "Upgrade refused: as <user> only the PR path is allowed here". The rule checks ownership, not a username, so other hosts and a successor's login keep working. agent's PR-only clone has no venv, so it only opens PRs: a sync there would report an upgrade while William's live stack stayed where it was. `STACK_ALERTS_SYNC_USER=<user>` overrides the rule and names the only user allowed to sync. After the cutover an approval opens a PR; William's stack upgrades when that PR is merged and his checkout is pulled.

1. QF f6 run 2 (a reviewed sudo script William runs, after agent's clone and agent-bot credentials are set up per "Nightly maintenance in the agent clone") moves the poller and the sender together to agent. They share the pending-alert state file, so they never run as two users. It sets STACK_ALERTS_PR_MODE=1 and STACK_ALERTS_WORK_DIR=agent's clone. `check-run` the next morning confirms the move; `rollback` restores the saved crontabs byte-exact.
2. Approve an alert and verify that Telegram reports the lockfile PR result.

By hand, without the script (as root):
- Save the three crontabs: `crontab -l -u bill > /root/cron.bill`, and the same for agent and uj-notify.
- Delete the `uncle-j-stack-alerts-poll` and `uncle-j-stack-alerts-send` lines and their markers with `crontab -e -u bill`.
- Add them to `crontab -e -u agent` with agent's paths and `STACK_ALERTS_PR_MODE=1 STACK_ALERTS_WORK_DIR=<agent clone>`.
- Undo: `crontab -u bill /root/cron.bill`, and the same for agent and uj-notify.

For a local retry, use the by-hand command from the failure reply. Substitute the approved checkout and package names in this example, repeating `--upgrade-package` for each package.

```bash
cd "<checkout>" && uv lock --project . --upgrade-package "<package>" && uv sync --inexact --project .
```

Unset both environment variables to restore local upgrades in the default checkout. Use `git revert <commit>` to undo the implementation.

## Lock drift

### Runbook

#### Get inputs

Have Python 3, uv, the checkout’s `uv.lock`, the target venv’s Python, and `config/venv-extras.txt`. The check asks uv for an exact locked dry run and inspects installed package metadata. The wrapper reads no credentials.

#### Install

Nothing to install; run: `python3 scripts/lock_drift.py`.

#### Configure

`--venv` defaults to the checkout’s .venv. `--extras` defaults to `config/venv-extras.txt`, one package name per line with optional # comments and blank lines. The check allows the documented extras and their dependencies. Where langfuse is installed, it's compared with the lock's group `tracing`. `--json` defaults to false. `LOCK_DRIFT_TIMEOUT` defaults to 90 seconds per subprocess. The script sets `UV_PROJECT_ENVIRONMENT` to the selected venv and `UV_PYTHON_DOWNLOADS` to never for the uv call.

#### Verify

Run `python3 scripts/lock_drift.py`. A clean environment prints `Stack venv matches uv.lock (allowing documented extras).` and exits 0. Exit 1 means drift and 2 means setup or usage failure.

#### Undo

Nothing installed; delete any captured report if you want. The command makes no package changes. If you separately ran a removal command printed in the report, the same report gives its undo command.

## Doc claims

### Runbook

#### Get inputs

Have Python 3, Git and the checkout’s Markdown and justfile. The checker uses just to list recipes when available and can read recipe headers directly when the binary is missing. Use `bench/doc-claims-baseline.txt` to exempt known findings.

#### Install

Nothing to install; run: `python3 scripts/doc_claims.py --baseline bench/doc-claims-baseline.txt`.

#### Configure

`--json` defaults to false and emits the misses as JSON. `--baseline` defaults to unset and reads a list of known misses. `--write-baseline` defaults to unset and writes the remaining misses to a selected path with TODO reasons. Baseline lines use `doc|kind|claim|reason`. Blank lines and comment lines are ignored. No environment variables are read directly.

#### Verify

Run `python3 scripts/doc_claims.py --baseline bench/doc-claims-baseline.txt --json`. A clean check prints `[]` and exits 0. The default text format prints nothing for a clean check. Exit 1 means unresolved claims, and 2 means setup, baseline or argument error.

#### Undo

Nothing installed; delete a newly generated baseline or captured report if you want. Restore the earlier baseline if you overwrote it. There is no cron or feature tag.

## Changelog and handoff fragments

### Get inputs

Use the date, a short topic, and the full changelog or handoff entry for the PR.

### Install

Use Python 3 and Just from the checkout root. The compiler comes with the checkout.

### Configure

The `mandatory` list in `.session-end.yml` names the documents the guards check when code changes.

1. Write each full entry in `changelog.d/` or `handoff.d/` as `YYYY-MM-DD-<topic>.md`. Start with `## YYYY-MM-DD — title` and stage the fragment with your PR.
2. To roll up pending entries, run `just changelog` and commit the updated documents and fragment deletions.

### Verify

Run `just changelog-check`. It exits 1 while fragments are pending and 0 once they have been compiled. Review the inserted entries and deletions with `git diff` before committing the rollup.

### Undo

Revert the PR to undo its changes. Fragments are plain files. Reverting a rollup restores its fragments and removes the compiled entries.

## Clean-install gate

### Runbook

#### Get inputs

Have Bash, Git, Docker with a running daemon, tar and disk space for the image, checkout and uv cache. The container needs network access for install dependencies and model downloads. The gate uses a Claude shim and does not read a live Claude credential.

#### Install

Nothing to install; run: `bash scripts/clean-install-gate.sh`. This runs the real installer inside a disposable container.

#### Configure

- `--worktree` packages tracked and non-ignored untracked files as they are on disk. The default packages HEAD. `--inside` is the internal container entry point, off on the host.
- `GATE_IMAGE` defaults to `debian:bookworm-slim`. `GATE_CACHE` defaults to `$HOME/.cache/uncle-j-install-gate`. `HOME` comes from the shell. `GATE_SHIM_PLUGIN_FAIL` defaults to 0. A value of 1 simulates plugin install failure.
- `HOST_UID` and `HOST_GID` are supplied by the host launcher for ownership of artifacts and fall back to 0 inside the container. The shim reads `GATE_DIR` (default `/gate`) for its call log and `CLAUDE_HOME` (default the shim user’s ~/.claude) for plugin state.
- There is no gate-specific config file.

#### Verify

Run `bash scripts/clean-install-gate.sh`. Success ends with `GATE: pass (${INSTALL_SECONDS} s; target 900 s)` and exits 0. Exit 1 means the installer or a check failed. Exit 2 means Docker was unavailable or the source archive could not be prepared.

#### Undo

Nothing installed; delete `state/clean-install-gate.log` and `state/clean-install-gate-claude-calls.log` if you want. The temporary container and staging directory are removed automatically. The uv cache can be removed when no other gate uses it, at the cost of repeat downloads. There is no cron or feature tag.

## Idempotence gate

### Runbook

#### Get inputs

Have Bash, Git, Docker with a running daemon, tar and disk space for the image and uv cache. The container needs network access for install dependencies. The gate uses shims for external calls. It runs installers twice and compares captured state and Claude calls.

#### Install

Nothing to install; run: `bash scripts/idempotence-gate.sh`.

#### Configure

`--worktree` checks tracked and non-ignored untracked files from disk. The default checks HEAD. `--inside` is the internal container mode, off on the host. `GATE_IMAGE` defaults to `debian:bookworm-slim`. `GATE_CACHE` defaults to `$HOME/.cache/uncle-j-install-gate`. `HOME` comes from the shell. The launcher passes `HOST_UID` and `HOST_GID` to fix artifact ownership, with 0 as the container fallback for each. There is no gate-specific config file.

#### Verify

Run `bash scripts/idempotence-gate.sh`. Success prints `GATE: pass ($(cat "$work/seconds") s)` with elapsed seconds and exits 0. Exit 1 means differences. Exit 2 means blocked, including invalid usage or a container that did not complete.

#### Undo

Nothing installed; delete `state/idempotence-gate.log` if you want. The container and temporary staging directory are removed automatically. Keep the shared uv cache for repeat runs, or delete it when other gates are idle. There is no cron or feature tag.

## sudo-handoff-check Stop hook

### Runbook

#### Get inputs

Have Claude Code, Bash, readlink with canonical path support, Python 3 and jq for installer wiring. Keep the checkout available because the installed hook symlink resolves back to it. The wrapper runs `scripts/sudo_handoff_check.py`. The hook reads Stop-event JSON on stdin, with assistant text or a readable transcript and the working directory for relative paths. No credential is required.

#### Install

Run `bash install-reliability.sh`. This is the reliability layer installer and also installs other components. It links discipline hooks under the Claude directory and, if settings.json exists, uses jq to add an entry to its Stop hooks if a command containing sudo-handoff-check.sh is absent. The entry uses `bash ~/.claude/hooks/discipline/sudo-handoff-check.sh || exit 0` with a timeout of 10 seconds.

#### Configure

The hook accepts no flags. `SUDO_HANDOFF_CHECK` defaults to unset, with `off` bypassing the check. `CLAUDE_CODE_ENTRYPOINT` defaults to empty, and a value beginning with sdk bypasses the check. `SUDO_HANDOFF_LOG` defaults to `~/.claude/state/sudo-handoff.jsonl`, with one block record per line containing time, working directory, path count and reasons. The installer uses `CLAUDE_HOME` or defaults to `$HOME/.claude` for its settings and links. The wired command still uses the literal default hook location shown above. Claude settings are JSON, with the command inside the `hooks.Stop` array.

#### Verify

Run `bash hooks/discipline/sudo-handoff-check.sh` with Stop payload JSON on stdin. An empty object exercises the quiet path, which emits no stdout and exits 0. A privileged handoff involving an untrusted source with a missing or invalid hash returns JSON with `"decision": "block"` and a reason starting `Privileged handoff requires a verified source hash. Add the indicated line for each file:`. It still exits 0 because Claude acts on the JSON. Errors fail open. Check installer output for `sudo-handoff-check Stop hook wired into settings.json` or `sudo-handoff-check Stop hook already wired in settings.json`.

#### Undo

Set `SUDO_HANDOFF_CHECK=off` in Claude’s environment to bypass the check. To remove it, delete just its command entry from the Stop array and remove the installed sudo-handoff-check.sh symlink. The JSONL log can be deleted if the history is no longer needed. There is no cron or feature-file tag.

## handoff-watch-check Stop hook

### Runbook

A run file is a script handed to William as `bash ~/<file>` that writes its output to `william-run.log`. Whoever hands one over must already be watching that log, so a failed run is seen at once. This Stop hook blocks the final message once when it hands over such a file and no watch on the log was started since William's last message.

#### Get inputs

Have Claude Code, Bash, readlink with canonical path support, Python 3 and jq for installer wiring. Keep the checkout available because the installed hook symlink resolves back to it. The wrapper runs `scripts/handoff_watch_check.py`. The hook reads Stop-event JSON on stdin and needs `transcript_path`; without it the hook stays quiet. No credential is required.

#### What it checks

1. The final assistant message has, in a fenced block or inline code (block quotes skipped), `bash` or `sudo bash` followed by a path starting `~/`, `$HOME/`, `${HOME}/` or `/home/<user>/`.
2. That path is a regular file of at most 1 MB whose text contains `william-run.log`. Other files never trigger it.
3. A watch counts if, after the last message William typed (tool results and background-task or Monitor notifications don't count as his messages), there's a `Monitor` call, or a `Bash` call with `run_in_background: true`, whose input names `william-run.log`.

If 1 and 2 hold and 3 doesn't, the hook blocks with one line per file: `<file> writes william-run.log: arm a Monitor on william-run.log for its === marker before handing it over.` A watch armed in an earlier turn doesn't count, so handing the file over again in a later turn blocks once more. Re-arming the watch is cheap.

#### Install

Run `bash install-reliability.sh`. It links discipline hooks under the Claude directory and, if settings.json exists, adds a Stop entry `bash ~/.claude/hooks/discipline/handoff-watch-check.sh || exit 0` with a timeout of 10 seconds, unless one is already there.

By hand, the same steps, from the checkout:

1. `ln -sf "$PWD/hooks/discipline/handoff-watch-check.sh" ~/.claude/hooks/discipline/handoff-watch-check.sh`
2. `cp ~/.claude/settings.json ~/.claude/settings.json.bak`
3. `jq '.hooks.Stop += [{"hooks":[{"type":"command","command":"bash ~/.claude/hooks/discipline/handoff-watch-check.sh || exit 0","timeout":10}]}]' ~/.claude/settings.json.bak > ~/.claude/settings.json`

#### Configure

The hook takes no flags. `HANDOFF_WATCH_CHECK=off` bypasses it. A `CLAUDE_CODE_ENTRYPOINT` starting with `sdk` bypasses it. `HANDOFF_WATCH_LOG` defaults to `~/.claude/state/handoff-watch.jsonl`: one line per block (`ts`, `cwd`, `files`), and one line per error swallowed while failing open (`ts`, `cwd`, `error` = the exception type). It reads at most the last 2 MiB of the transcript, so a watch armed very early in a huge turn can be missed; that costs one extra block.

#### Verify

Run `python3 -m pytest tests/test_handoff_watch_check.py`. By hand: `echo '{}' | bash hooks/discipline/handoff-watch-check.sh` prints nothing and exits 0. A payload whose `last_assistant_message` hands over a run file with no watch in `transcript_path` prints JSON with `"decision": "block"`. Check installer output for `handoff-watch-check Stop hook wired into settings.json` or `handoff-watch-check Stop hook already wired in settings.json`. Read `~/.claude/state/handoff-watch.jsonl` for `error` lines; any means the hook is failing open.

#### Undo

Set `HANDOFF_WATCH_CHECK=off` in Claude's environment to bypass it. To remove it: `cp ~/.claude/settings.json ~/.claude/settings.json.bak`, then `jq '.hooks.Stop |= map(select(all(.hooks[]?; (.command // "") | contains("handoff-watch-check.sh") | not)))' ~/.claude/settings.json.bak > ~/.claude/settings.json`, and remove the `~/.claude/hooks/discipline/handoff-watch-check.sh` symlink. The JSONL log can be deleted when its history is no longer needed.

## Memweave WAL

### Runbook

#### Get inputs

Have the Memweave venv’s Python with sqlite3, an existing index database at `~/.uncle-j-memory/.memweave/index.sqlite` or a supplied path, and permission to change its journal mode. Wait for transactions to finish before switching. Keep users of the store on the same host. Back up using SQLite’s backup mechanism or after a checkpoint. [Memweave WAL upstream note](upstream/memweave-wal.md)

#### Install

Run `.venv-memweave/bin/python scripts/memweave/mw_wal.py` to set WAL mode. The indexer and search path also attempt this on open. The mode is stored in the database. There is no cron.

#### Configure

`--db` defaults to the index path above. `--check` reads the current mode without changing it, and takes precedence if combined with `--undo`, which requests DELETE journal mode. Both default to false. There are no environment variables or config files read by the helper.

#### Verify

Run `.venv-memweave/bin/python scripts/memweave/mw_wal.py --check`. A store using WAL prints `wal`. Successful checks and switches exit 0. A deferred switch prints `deferred` and an absent database on a switch prints `missing`. Both exit 1. Argument errors exit 2. A check can raise an SQLite error when the database cannot be opened.

#### Undo

Stop indexers and search clients that automatically request WAL, then run `.venv-memweave/bin/python scripts/memweave/mw_wal.py --undo`. Success prints `delete`. A later index or search can re-enable WAL because there is no persistent off switch in this helper. Preserve the index and its SQLite sidecar files. Let SQLite manage them when changing modes, since committed pages may still be in the WAL.

## Worktree cleanup

### Runbook

#### Get inputs

Have Python 3.9 or later and Git, a checkout to inspect, and access to its `origin` remote for apply mode.

#### Install

Run `just worktree-cleanup` or `python3 scripts/worktree_cleanup.py` from the checkout. The script is ready to use from the repository.

#### Configure

`--base` selects the commit or ref that must contain each candidate's tip and defaults to `origin/main`. `--repo` selects the checkout and defaults to the current directory. The script protects the main worktree and the selected checkout.

Launcher files matching `~/qf*` protect worktrees they reference by absolute path, including paths to files inside the tree. Under sudo, `~` uses the repository owner's home. Repeat `--pins` to replace the default with one or more quoted globs, such as `--pins '~/qf*' --pins '~/bin/start-*'`. Cleanup scans the first 1 MiB of each matching regular file and reports `KEEP` with `pinned by` and the file names.

#### Verify

Review the dry run's `KEEP` and `REMOVE` lines and save the printed tip SHAs. Pass `--apply` to fetch from origin and perform cleanup. A fetch failure stops cleanup before any removal. Review the results and confirm the remaining checkouts with `git worktree list`.

An unreadable pin file triggers a preview warning and blocks cleanup during the initial apply scan. Cleanup checks pins again before each removal. A new pin protects that tree, and a read failure stops further removals.

`--apply` refuses while other login users' processes can't be inspected. Running with `sudo` is supported. The `/proc` scan runs as root, and Git runs as the owner of the repository's common Git directory.

```bash
sudo python3 scripts/worktree_cleanup.py --repo /opt/proj/Uncle-J-s-Refinery --apply 2>&1 | tee -a ~/.local/state/quality-framework/william-run.log
```

To do this by hand, run `git fetch -q origin` and `git worktree list --porcelain`. For each candidate outside the main and current checkouts, confirm it is unlocked and review `git -C <path> status --porcelain --untracked-files=all`. Clear any verified tool leftovers at the root (the untracked `.venv` symlink and untracked files in `.first-run-gate/`). Record the tip SHA and confirm `git merge-base --is-ancestor <sha> <base>` exits zero. Run `git worktree remove <path>` and, after it succeeds, `git branch -d <branch>` if the worktree had a branch.

#### Undo

While the branch exists, recreate its worktree with `git worktree add <path> <branch>`. If `git branch -d` deleted the merged branch, restore it with `git branch <name> <sha>` using the recorded tip SHA, then recreate the worktree. For a detached worktree, use `git worktree add --detach <path> <sha>`.

## Nightly maintenance in the agent clone

### Runbook

Use this procedure to run three of William's jobs as the agent account: the
03:00 `scripts/auto-maintain.sh`, the 09:00 `scripts/stack-alerts-send.sh` and
the two-minute `scripts/stack-alerts-poll.sh`. As agent they only open PRs. One
is for documentation commits, one for lock updates and one for an approved
package upgrade. Review and merge them through the normal PR workflow.

agent never reads William's checkout. `/opt/proj` stays `0750 bill:bill`:
granting traverse would expose every world-readable project under it. Instead
agent has two checkouts of its own, both over HTTP(S):

- **The runner** (`/home/agent/uj-runner`) is a plain clone of the base
  repository, detached at upstream `main`. All three jobs run from here, and the
  poller's and sender's state lives in its `state/`. It needs no venv: the jobs
  use the system `python3`, agent's `uv` and agent's `claude`. The 03:00 line
  fast-forwards it to upstream `main` before maintenance runs.
- **The work clone** (`/home/agent/Uncle-J-s-Refinery`) has origin set to the
  agent-bot fork and upstream set to the base repository. Maintenance and the
  poller write here: `AUTO_MAINTAIN_CLONE_DIR` and `STACK_ALERTS_WORK_DIR` both
  name it. It has its own `.venv`, which auto-maintain uses explicitly
  (`UV_PROJECT_ENVIRONMENT=<clone>/.venv`), and its `.env`.

The two must be separate. auto-maintain refuses a clone that is also the code it
runs from, and it switches the clone to a dated branch mid-run.

pushes to Refinery main are refused for everyone by branch protection (enable_push off, no whitelist); merges are limited to bill; agent-bot has read-only access and works through its fork; these script checks are defense in depth.

#### Get inputs

- HTTP(S) Gitea URLs for the base repository and the agent-bot fork.
- agent's Gitea credential (agent's `~/.git-credentials` entry for the Gitea host).
- The Telegram keys from `/etc/uj-notify/secrets.env`.
- A logged-in Claude for agent.

#### Install

QF f6 run 2's `setup` does steps 2 to 5 as root, running each one as agent
through `runuser`. Re-running it is safe. By hand:

1. In a login shell as agent, run `claude auth login` and complete the login.
   Confirm `claude -p` works from a non-interactive shell.
2. Install a standalone uv for agent in `~/.local/bin`, using the official
   installer with `UV_INSTALL_DIR=~/.local/bin` and `UV_NO_MODIFY_PATH=1`.
   William's uv is a pipx venv link and can't be copied.
3. Run `git clone <fork-url> ~/Uncle-J-s-Refinery`. In it, run
   `git remote add upstream <base-url>`, `git fetch upstream main` and
   `git checkout -B main upstream/main`.
4. Run `git clone <base-url> ~/uj-runner` and
   `git -C ~/uj-runner checkout --detach origin/main`.
5. In the work clone, run `uv venv --copies` and then `uv sync --inexact`.
   The venv's links must stay inside the clone. Write `~/Uncle-J-s-Refinery/.env`
   (agent, 0600) with `GITEA_TOKEN`, `GITEA_URL`, `GITEA_API`,
   `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Copy the values; never echo
   them.

Token copies: the Telegram bot token now lives in `/etc/uj-notify/secrets.env`
and agent's `.env`. The agent-bot token lives in agent's `~/.git-credentials`
and agent's `.env`. A rotation updates both places, then re-runs `setup`.

#### Configure

agent's crontab gets three lines. Each starts with `env -i`, agent's `HOME` and
`PATH`, `CLAUDE_BIN=<agent>/.local/bin/claude` and `STACK_ALERTS_PR_MODE=1`.
f6 run 2's `apply 2` installs them:

- poll, every two minutes:
  `UJ_SECRETS_FILE=<clone>/.env STACK_ALERTS_WORK_DIR=<clone> bash <runner>/scripts/stack-alerts-poll.sh`
- send, at 09:00:
  `UJ_SECRETS_FILE=<clone>/.env bash <runner>/scripts/stack-alerts-send.sh`
- maintenance, at 03:00: first `bash <runner>/scripts/agent-runner-update.sh <runner>`
  fast-forwards the runner to the base repo's main (by hand, as agent:
  `bash scripts/agent-runner-update.sh ~/uj-runner` from the runner). It refuses a runner with
  changed tracked files and anything that isn't a fast-forward. Each failure
  writes one line to the cron log and sends one Telegram alert, and maintenance
  then runs on the old code. Then run
  `AUTO_MAINTAIN_PR_ONLY=1 AUTO_MAINTAIN_CLONE_DIR=<clone> timeout 7200 bash <runner>/scripts/auto-maintain.sh`.

Output goes to `<clone>/state/f6-{poll,send,am}-cron.log`.

In PR mode the poller locks in the work clone under
`<clone>/state/uv-lock.lock`, the same guard auto-maintain holds for its whole
run, so the two never write the clone at once. Because the clone has an
`upstream` remote, the poller opens the lock PR against the base repository
(`uv-lock-pr.py --upstream-repo`). Afterwards it restores `uv.lock`, so the
03:00 run doesn't find a dirty clone. A lock that was already dirty is left alone.

auto-maintain refuses a dirty clone before fetching. It starts from upstream
`main` on `<auto/maintain-YYYYMMDD>`, pushes to the fork and opens PRs against the
base repository with `<fork-owner>:<branch>` heads. If it can't get the uv lock
guard within 120 seconds, it alerts and skips uv maintenance.

The sender runs from the runner, which has no Langfuse template, so agent's
pitches leave out Langfuse images (BACKLOG q94).

#### Verify

- `sudo /root/stage1-exit-sudo-5.sh check` proves every piece above as root
  without changing anything. It includes a dry poll run as agent from the runner.
- The morning after `apply 2`, `check-run` confirms that each job ran as agent and
  that William's job logs are quiet. It also reports the runner's HEAD against
  upstream `main`.
- By hand as agent:
  `AUTO_MAINTAIN_PR_ONLY=1 AUTO_MAINTAIN_CLONE_DIR=~/Uncle-J-s-Refinery bash ~/uj-runner/scripts/auto-maintain.sh --dry-run`.
  Then read `~/Uncle-J-s-Refinery/state/auto-maintain.log`.

#### Undo

- `sudo /root/stage1-exit-sudo-5.sh rollback` restores both crontabs
  byte-exact.
- `rollback setup` lists, by path, what `setup` created: the two checkouts,
  agent's uv and the `.env`. After the list is shown, it removes only those.
  Anything that was there before `setup` stays.
- Close any unwanted open PRs, and revert merged ones through the normal
  revert workflow.

## dream-pull

Run as bill to copy the nightly dream Markdown from uj-notify into bill's dreaming output and Memweave memory. Held playbooks go to the local review queue as `held-<YYYY-MM-DD>T<HHMM>.md`. Bill needs read access to the artifacts and directory listing and traversal access to their source directories.

uj-notify's clone has no venv, so its 09:00 dream line sets `DREAM_PYTHON=/usr/bin/python3`. dream.sh's inline Python uses only the standard library. With `DREAM_PYTHON` unset, dream.sh still requires the stack venv, as before.

On uj-notify, dream writes everything William sees into `/var/lib/uj-notify/state/outbox`. It sets `DREAMING_OUTPUT_DIR=<outbox>/.claude/dreaming-output` and `DREAM_PENDING_DIR=<outbox>/dream-pending-review`, and dream-pull reads with `DREAM_PULL_SRC_HOME` and `DREAM_PULL_SRC_STATE` both set to the outbox. bill gets traverse-only ACLs on uj-notify's home and state (no listing) and read on the outbox. `dreaming.env`, which holds the Langfuse keys, stays unreadable to bill. Unset, both dream variables keep the old paths.

Install with `bash scripts/dream-pull.sh --install-cron` as bill. This adds a separate 09:30 line to bill's crontab using the checkout's absolute path and a 300-second timeout. If the tagged line is already installed without the timeout, add `timeout 300` before `bash` in `crontab -e`.

```cron
30 9 * * * PATH=/usr/local/bin:/usr/bin:/bin timeout 300 bash /path/to/repo/scripts/dream-pull.sh # dream-pull
```

| Environment setting | Default |
| --- | --- |
| `DREAM_PULL_SRC_HOME` | `/var/lib/uj-notify` |
| `DREAM_PULL_SRC_STATE` | `/var/lib/uj-notify/state` |
| `DREAM_PULL_SRC_UID` | UID of the `uj-notify` account |
| `DREAM_PULL_OUT_DIR` | `$HOME/.claude/dreaming-output` |
| `DREAM_PULL_MEMWEAVE` | `$HOME/.uncle-j-memory/memory` |
| `DREAM_PULL_PENDING` | `<repo>/state/dream-pending-review` |
| `DREAM_PULL_MAX_BYTES` | `1048576` per file |
| `DREAM_PULL_MAX_FILES` | `20` destination writes per run |
| `DREAM_PULL_STALE_HOURS` | `26`, measured from local midnight on the newest accepted dream filename date |
| `DREAM_PULL_ALERT` | `bash <repo>/scripts/qf-alert.sh` |

Both source directories and their files must belong to the configured source UID. The pull fails if the default account cannot be resolved. Each source directory must be on the same device as its parent and contain at most 5000 entries (old notes stay there and are skipped). Dream filenames may date back up to three local calendar days. Held filenames must carry a timestamp within the preceding 72 hours. Source files must be regular files with one hard link, valid UTF-8, no NUL bytes, and a modification time no more than five minutes in the future.

Each run can write up to 8 MiB across all destinations. A dream written to both destinations counts twice toward the file and byte limits. Identical files use no copy budget. If an existing destination is more than two days old by modification time, the pull refuses a differing source and preserves the destination.

Run `bash scripts/dream-pull.sh` by hand and check `state/dream-pull.log` for copy counts and refusal details. Refusals generate one summary alert per run. A refused source directory counts as one refusal. Alert commands have a 30-second timeout. A run that finds the log locked records a skip and exits 0. A missing or stale dream exits 1 and triggers a separate alert once per local calendar day. To pause copying, add a line containing `dream-pull` to `state/disabled-features`.

To undo the installation, run `crontab -e` as bill and remove the line ending in `# dream-pull`.

## Repo scout on the agent account

### Runbook

On the agent account the repo scout doesn't write into a shared checkout. It works in its own clone on a branch, `scout-auto`, and sends its finds and answers to main through one pull request. The PR is opened by agent-bot with an AGit push, the same way as the tier PRs. `scripts/scout/publish.py cycle` does the three steps:

1. **Prepare.** Fetch `origin/main` and check out `scout-auto`. A new branch, or one whose tip is already in main (its PR was merged), starts again from `origin/main`. Otherwise the branch is rebased onto `origin/main`, so finds and answers not merged yet carry over. A rebase conflict is aborted and the cycle stops before scout runs.
2. **Run scout** (`scripts/scout/run.py run`), which writes `scout/answers.json` and its find and handoff pages.
3. **Publish.** Every changed path must be `scout/answers.json`, `scout/finds/<slug>.md` or `scout/handoffs/<slug>.md`. Anything else stops the cycle without pushing. The changes are committed, and the branch is pushed with `git push origin HEAD:refs/for/main -o topic=scout-auto -o title=... -o description=... -o force-push=true`. Every cycle updates the same PR until William merges it.

Before the push, the cycle checks the whole outgoing range again: every file that differs from `origin/main` must be on the allowlist and be a plain file (mode 100644, no symlink, no deletion). Git runs with no repo hooks (`core.hooksPath=/dev/null`) and no fsmonitor.

**Threat model.** The agent account runs main's code by design, like auto-maintain. Main is protected, and a compromised main is out of scope. The cycle keeps scout's inputs (GitHub data, model output) from reaching anything but scout's own files. Accepted: a rebase can drop a scout commit whose change main already has; `answers.json` rebuilds on the next run. **Not yet proven:** that `-o force-push=true` updates an existing AGit PR in place (qf-canary #21 proved only a first AGit push). The go-live root script proves it first: its check mode, run as agent, pushes one commit to a qf-canary topic, then a rewritten commit to the same topic with `-o force-push=true`. It passes only if exactly one open PR has that topic and its head is the second commit. Then it closes that PR unmerged. If the check fails, the script refuses to swap the cron line. (Claude sessions can't run this check: the push guard reads an AGit push as a push to main, BACKLOG q118.)

#### Get inputs

- The agent account, with agent-bot's Gitea credential in its git credential store (the same one #2 and #4 use).
- A **dedicated** clone of the Refinery for scout. Never point the cycle at agent's shared work clone: the cycle leaves it on `scout-auto`, which would break the jobs that expect `main`.
- The Telegram and GitHub settings scout already reads (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` from the environment or `<clone>/.env`; `gh` on PATH).
- The heartbeat folder, so the other account's health check can tell whether scout and the Telegram gateway still run. Make it once, as the agent account, with `(umask 022; mkdir /srv/agent-outbox/heartbeat)`; under a stricter umask the other account can't open it. Don't `chmod` it afterwards: agent isn't in the folder's group, so `chmod` silently drops the setgid flag, and the other account then can't read the files. `ls -ld` should show `drwxr-sr-x` and group `agentread`. To repair it, remove the folder and make it again.
- Telegram taps: scout reads `<clone>/state/scout-callbacks.jsonl` unless `UJ_STATE_DIR` is set. The gateway writes that file under its own checkout, so the move to agent comes after the gateway runs as agent and writes into this clone's `state/` (or is pointed at it).

#### Install

By hand, as agent:

1. `git clone http://<gitea>/bill/Uncle-J-s-Refinery.git ~/scout-clone`
2. `cd ~/scout-clone && just scout-cycle` once, and check that it prints `publish: pushed` or `publish: nothing`.
3. Add one cron line for agent: `15 4 * * * cd $HOME/scout-clone && PATH=/usr/local/bin:/usr/bin:/bin python3 scripts/scout/publish.py cycle >> $HOME/scout-clone/state/scout.log 2>&1`.
4. Remove bill's `uncle-j-repo-scout` line, so only one account runs scout.

The root script that does steps 3 and 4 for William comes later. It runs after the gateway moves, and its check mode includes the qf-canary AGit double-push proof above.

#### Configure

`publish.py cycle --repo <dir>` picks the clone; the default is the clone the script runs from. The kill switch is scout's own `uncle-j-repo-scout` tag in `disabled-features`: a switched-off cycle exits 0 without touching git. Only one cycle runs at a time (a lock in the clone's git directory); a second exits 1 and logs `publish: another cycle is running; skipped`. Failures are logged to `scout.log` with a `publish:` prefix, and the cycle exits 1.

#### Verify

`python3 -m pytest tests/test_scout_publish.py` runs the cycle against a local bare repo. On the real clone: `git -C ~/scout-clone log --oneline origin/main..scout-auto` lists the commits waiting in the scout PR, and Gitea shows one open PR from agent-bot with topic `scout-auto`.

#### Undo

Put `uncle-j-repo-scout` in `disabled-features`, or remove agent's cron line, and restore bill's line from `features/repo-scout/install.sh`. Close the scout PR in Gitea if it's open. Run `git -C ~/scout-clone checkout main` to leave the branch; delete `~/scout-clone` when it's no longer wanted.

## Telegram bots

`just telegram` does the daily chores for our bots from the terminal. It reads each token from the settings file where it already lives, and never prints one or puts one on a command line.

| Chore | Command |
| --- | --- |
| Which bots are there, and what uses each | `just telegram list` |
| Does each token work, can the bot write to the chat, do messages pile up | `just telegram check` (exit 1 when something is wrong; the chat shows "typing…" for a moment) |
| Find a chat's number | Send the bot a message in Telegram, then `just telegram chat-id BOT` |
| Send a test | `just telegram send BOT "hello"` |
| Store a new token | `just telegram set-token BOT` |

**Add a bot.** Put it in `config/telegram-bots.toml`, or in `~/.config/uj-telegram/bots.toml` when it belongs to another project. The first file explains each line.

**Change a token.** In Telegram, open @BotFather, send `/revoke` and pick the bot (menu names from memory, 2026-12-29). The old token stops at once, so alerts stop too until the next step. Then run `just telegram set-token BOT` in your own terminal and paste the new token; it stays hidden. The tool tries it first and refuses a token of another bot. It writes only the token's line, and then names what else needs the new token. There's no way back to the old token, because Telegram has cancelled it.

**Create or delete a bot.** Not built. Telegram only lets a person do this, in a chat with @BotFather. Since 2026-04-03 a "manager" bot can also create bots from a link that a person confirms, and change those bots' tokens itself (core.telegram.org/bots/features, Managed Bots).

**Verify.** `just telegram check` prints `OK` for each bot. **Undo.** Remove the recipe from the justfile; nothing runs in the background.

## Telegram work spool

The gateway reads credentials from `UJ_SECRETS_FILE` (an absolute path) or
`PROJ_ROOT/.env` when unset. Inline `/work` and skill promotion use
`QF_TELEGRAM_WORK_ROOT` or default to `PROJ_ROOT`. An override must be an
absolute path to an existing directory separate from the runner, with no
nesting in either direction and no symlink at the final component.

When `TG_WORK_SPOOL_DIR` is set, the Telegram poller queues sanitized `/work`
prompts after the existing chat allow-list, age, and rate-limit checks. Telegram
gets a queue ID. The agent user's timer claims at most one job per run, runs
Claude in the agent's clone, scans and escapes the reply, and sends it through
the notification backend to the job's chat. With the variable unset, the poller
uses its existing inline route and the drainer exits immediately.

| Setting | Where | Value |
| --- | --- | --- |
| `TG_WORK_SPOOL_DIR` | Poller and drainer | The same absolute, real spool directory. An empty value is invalid. |
| `AGENT_WORK_CLONE` | Drainer | Absolute path to the agent's own Git clone, outside William's checkout. |
| `PROJ_ROOT` | Drainer | Absolute path to William's checkout. Defaults to the wrapper's checkout. The agent clone must be separate from both. |
| `WORK_SPOOL_WRITER_UID` | Drainer | Numeric UID of the poller. Defaults to the UID of `uj-notify` and fails closed if that user is unknown. |
| `WORK_SPOOL_TIMEOUT` | Drainer | Positive whole seconds. Defaults to 1800. The Python wait adds a 15-second backstop. |
| `WORK_SPOOL_MAX_AGE` | Drainer | Maximum queue age in positive whole seconds. Defaults to 3600. |
| `CLAUDE_BIN` | Drainer | Optional executable override. Defaults to `claude` on the service's PATH. |
| `TELEGRAM_BOT_TOKEN` | Drainer | Supply through the system unit's root-owned environment file. The destination comes from the job. |

### Enable the handoff

1. William creates the spool with mode `2770`, owner `uj-notify`, and group
   `agent` using `sudo install -d -m 2770 -o uj-notify -g agent "<spool-dir>"`.
   The setgid bit gives new files the directory's group. The drainer verifies
   the spool and job owners. Use distinct poller and drainer accounts.
2. Install `work-spool-drain.service` as a system unit. Use a root- or
   bill-owned read-only checkout for the drainer. Keep its path, notification
   libraries, and executable search path outside the agent's control. Point
   `ExecStart` at the read-only checkout every time.

   ```ini
   [Service]
   Type=oneshot
   User=agent
   ExecStart=<readonly-refinery>/scripts/work-spool-drain.sh
   EnvironmentFile=<private-env-file>
   TimeoutStartSec=35min
   KillMode=control-group
   ```

   Set the drainer variables in the root-owned environment file with mode
   `0600` and make Claude's subscription login available to the agent.
   The system manager reads the file before starting the service as the
   agent. Adjust `TimeoutStartSec` if you raise the job timeout, allowing
   time for setup, the 15-second backstop, and the 30-second notification
   limit. Systemd can clean up descendants that create their own session
   because they remain in the service cgroup.

   Install `work-spool-drain.timer` as a system timer with
   `OnCalendar=minutely` under `[Timer]` and `WantedBy=timers.target` under
   `[Install]`. Run `sudo systemctl daemon-reload` and
   `sudo systemctl enable --now work-spool-drain.timer`.
3. Once the gateway poller runs as `uj-notify`, set `TG_WORK_SPOOL_DIR` in its
   cron environment. Send an authorized `/work` message and check for the queue
   ID, reply, and an entry in `<spool-dir>/done/`. Use
   `journalctl -u work-spool-drain.service` for drainer diagnostics.

The drainer supplies Claude with an allowlisted environment. It uses the
Telegram token for notification after Claude returns. Any token file readable
by the agent is also readable by Claude. A root-owned file prevents direct
file access, but the running drainer and its notification helpers still hold
the token under the agent UID. Claude or a background descendant can attempt
same-UID process inspection where host permissions allow it. Full token
isolation requires sending notifications from a separate service identity.

Each run retains the latest 50 agent-owned receipts in each of
`<spool-dir>/done/` and `<spool-dir>/failed/`. Unexpected owners and
invalid filenames are left in place and logged. The drainer unlinks each
claimed writer-owned file before running Claude. It rejects stale jobs and
records accepted IDs in mode-`0600` files under `<spool-dir>/seen/`.
The ledger grows with accepted jobs and shares the agent UID with Claude.
An interrupted run may leave a file in `<spool-dir>/processing/` or a seen
ID without a receipt. Check the journal before requesting the work again.
Claude may already have acted on the prompt.

To undo, unset `TG_WORK_SPOOL_DIR` in the poller's cron environment. This
restores inline execution under the poller's current account. Disable the
agent timer separately if it should stop consuming jobs already queued.

## QF approval service

`scripts/qf_approver/` is the local service that decides publish, send, spend, wipe and print requests for
anatomy-lab and writes each decision to a hash-chained action log (QF Stage 3, item 3.5, step 1b). The wrappers
(`qf-send` and the rest, built later) ask it over a unix socket; the agent never writes the log. It executes nothing
itself. `qf-approver-setup.sh` installs it as a system service. The human approval channel is a separate Telegram
bot (`scripts/qf_approver/telegram.py`) that runs inside the service as the qf-approver user. It isn't the
gateway's bot: it uses its own token, which bill can't read.

| Request | Decision today |
|---|---|
| publish | `blocked` (no approval path) |
| print | `blocked` (printer parked) |
| wipe | `blocked` (approved sheets are never overwritten) |
| send | asks William through the approval bot: `approved` only on his `/approve CODE` within 15 minutes; `denied` on `/deny`, on timeout, or when there's no channel or it isn't ready |
| spend | over the cap (`--spend-cap-usd`, default 0): `denied` without asking; else as send |

A request is one JSON line: `op` = `request`, `action`, `figure`, `invention`, `item_sha256` (lower-case hex),
`dest` (patentengine, attorney, gallery or other), `cost_usd`, `wrapper` (a short name and version of the calling wrapper).
Unknown keys or bad values get `{"ok": false}` and log nothing. The log holds only those fields, the decision, a
reason, a nonce, a timestamp, `seq` and `prev` (sha256 of the previous line), never content. The service refuses
to start if the existing log fails the chain check.

### Runbook

#### Get inputs

Sudo on the host, and Refinery main pulled into `/opt/proj/Uncle-J-s-Refinery` with this code merged. The live
layout: socket `/run/qf-approver/approver.sock` (folder qf-approver:qf-approver-clients 0750, socket 0660), log
`/var/lib/qf-approver/actions.log` (folder 0700, qf-approver only), code `/usr/local/lib/qf-approver` (root-owned),
bot folder `/etc/qf-approver` (root:qf-approver 0750) holding `bot-token` and `chat-id` (root:qf-approver 0640).
For the bot: a Telegram account on William's phone; the bot itself is created in the Telegram app.

#### Install

The script is `scripts/qf_approver/deploy/qf-approver-setup.sh`; the unit it installs runs
`/usr/local/lib/qf-approver/service.py` as qf-approver. On the host, William reads the script first, then runs:
`sudo bash /opt/proj/Uncle-J-s-Refinery/scripts/qf_approver/deploy/qf-approver-setup.sh`.
It stops before changing anything if `/usr/bin/python3` is older than 3.11, the unit or the user already exists,
or any of the unit, `service.py`, `log.py`, `cli.py` or `scripts/qf_approver/telegram.py` differs from its sha256 pin in the script. The output goes to
`~/.local/state/quality-framework/william-run.log` between `=== QF-APPROVER-SETUP` and `=== DONE ... rc=<n>`.
By hand, the same steps are:

1. `sudo groupadd --system qf-approver-clients`
2. `sudo useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --user-group qf-approver`
3. `sudo usermod -aG qf-approver-clients bill`
4. `sudo install -d -o root -g root -m 0755 /usr/local/lib/qf-approver`, then
   `sudo install -o root -g root -m 0644 scripts/qf_approver/{service,log,cli,telegram}.py /usr/local/lib/qf-approver/`
   and compare `sha256sum` of each with the pins in the script.
5. `sudo install -d -o root -g qf-approver -m 0750 /etc/qf-approver`
6. `sudo install -o root -g root -m 0644 scripts/qf_approver/deploy/qf-approver.service /etc/systemd/system/`
7. `sudo systemctl daemon-reload && sudo systemctl enable --now qf-approver.service`

A change to any pinned file needs a new pin in the script (the test fails otherwise) and a re-install:
`--undo`, then setup.

Set up the approval bot (William's hands, after setup). There's no command-line way to create a Telegram bot: it's
done in the Telegram app.

1. In Telegram, open a chat with `@BotFather`, send `/newbot`, and pick a name and a username. BotFather replies
   with the bot's token.
2. Put the token in its file. Run `sudo install -o root -g qf-approver -m 0640 /dev/null /etc/qf-approver/bot-token`,
   then `sudo vim /etc/qf-approver/bot-token` and paste the token as the only line.
3. In Telegram, open a chat with the new bot and send it `/start`, so it can message you.
4. Find your chat id. The service isn't polling yet (it needs both files), so this read doesn't clash with it:
   `sudo -u qf-approver sh -c 'curl -s "https://api.telegram.org/bot$(cat /etc/qf-approver/bot-token)/getUpdates"' | python3 -c 'import sys, json; print({u["message"]["chat"]["id"] for u in json.load(sys.stdin)["result"] if "message" in u})'`
   prints one number in braces. The token stays out of the command line and the shell history.
5. Save the id: `sudo install -o root -g qf-approver -m 0640 /dev/null /etc/qf-approver/chat-id`, then
   `sudo vim /etc/qf-approver/chat-id` and type the number as the only line.
6. `sudo systemctl restart qf-approver`. The service skips any messages already waiting and then polls.

To try the service by hand in a scratch folder, no sudo:

1. Start it: `python3 scripts/qf_approver/service.py --socket /tmp/qa/s.sock --state-dir /tmp/qa/state &`
2. Send a request: `printf '%s\n' '{"op":"request","action":"publish","figure":"memweave","invention":false,"item_sha256":"<64 lower-case hex>","dest":"other","cost_usd":0,"wrapper":"manual"}' | nc -U -q1 /tmp/qa/s.sock`
   (or the Python socket client in `tests/test_qf_approver.py`).
3. Stop it: `kill %1` (or the pid). The socket file is removed on exit.

#### Configure

- `--socket` and `--state-dir`: where it listens and where `actions.log` lives.
- `--spend-cap-usd` (default 0): a spend above it is denied without asking. At 0 every non-zero spend is denied
  and a $0 spend still goes to the approval channel.
- `scripts/qf_approver/cli.py` takes `--log <path>` for `verify` and `summary`.
- `--approval-dir` (the unit passes `/etc/qf-approver`): the folder with `bot-token` and `chat-id`. If either file
  is missing, empty, unreadable or (for `chat-id`) not a number, the service runs with no channel and denies every
  send and spend; the reason goes to the journal (`journalctl -u qf-approver`). Telegram being down at start doesn't
  stop the service either: it retries, and denies with `approval channel error` until it's through.
- The message: `send a3f09c21be47-7f2c1d -> attorney, $0.00. /approve a3f09c21be47-7f2c1d or /deny a3f09c21be47-7f2c1d`.
  The code is the first 12 hex of the item's sha256 plus a random 6-hex nonce, so an old `/approve` never matches a
  new request. The message never names the figure; the service refuses to send one that does.
- Only William's private chat counts: the chat id and the sender id must both equal `chat-id`, and the reply must
  arrive within 15 minutes of the request.
- Before approving, look the item up locally: `python3 scripts/qf_approver/approve.py show a3f09c21be47-7f2c1d`
  prints the figure, action, destination, cost and item sha256 (it asks the service over the socket; needs the
  qf-approver-clients group, so a new login after setup).
- Network: the unit allows AF_INET/AF_INET6 for the Telegram API, with no IP allow-list (the code is root-owned and
  pinned).

#### Check the latest action against an anchor

After each logged decision, including a denial, qf-send and qf-spend append the sequence number,
SHA-256 prefixes for the current row and row 1 (12 characters each), and UTC timestamp to `~/.local/state/quality-framework/approver-anchors.log`
(mode 0600). A write failure warns on stderr and leaves the decision unchanged. The nightly drift audit
checks the last anchor through the service. It skips a missing or empty file and reports a mismatch or
unreachable service through the usual new-finding alerts. Older lines lack the row 1 prefix and
still verify against the anchored row. A changed row 1 raises a chain restart alert. Check for
an unexpected rewrite before trusting the new log. Pause wrappers during reinstall so undo
can archive the anchors alongside the action log in `/home/bill/qf-drop/stage3`.

From the repository root, run this read-only check by hand. Look for `ok` set to true and the matching head.

```bash
read -r seq head remainder < <(tail -n 1 ~/.local/state/quality-framework/approver-anchors.log)
sg qf-approver-clients -c "python3 -c 'import sys; from scripts.qf_approver import client; print(client.verify(sys.argv[1], int(sys.argv[2])))' $head $seq"
```

A compromised qf-approver or root can lie to verification. An attacker with access to both files can
rewrite the log and anchors together. William's phone is the backstop. Each Telegram prompt ends with
`log seq N head H` for the log **before** that request. An anchor means "row N's hash starts with H":
the log may grow after it, and a later row doesn't make an older anchor fail. On a trusted machine with an
independent copy of the log, set `seq` and `head` from the phone and `copy` to the copy's path:

```bash
python3 scripts/qf_approver/cli.py verify --log "$copy" --min-seq "$seq" --expect-head "$head"
```

#### Verify

- `python3 -m pytest -q tests/test_qf_approver.py` passes.
- `python3 scripts/qf_approver/cli.py verify --log /tmp/qa/state/actions.log` prints `ok <n> lines head <sha12>`;
  this checks internal links. A valid-looking edit or deletion at the tail requires an independent anchor.
- `python3 scripts/qf_approver/cli.py summary --log /tmp/qa/state/actions.log` prints the last seq, the chain head
  and counts per action and decision.
- Modes: socket 0660, state folder 0700, log and lock 0600.
- `python3 -m pytest -q tests/test_qf_approver_setup.py` passes (pins match, unit and script agree, the installed
  layout runs outside the package).
- Live, after setup: the script ends `PROOF OK`. Each proof line by hand:
  `sudo -u bill test -w /var/lib/qf-approver/actions.log` fails; `sudo -u bill python3 -c "open('/var/lib/qf-approver/actions.log','ab')"`
  fails with PermissionError; `sudo -u bill ls /var/lib/qf-approver /etc/qf-approver` fails;
  `sudo -u bill test -w /usr/local/lib/qf-approver/service.py` fails; `sudo -u qf-approver test -x /etc/qf-approver`
  succeeds; `grep Groups /proc/$(systemctl show -p MainPID --value qf-approver)/status` lists the qf-approver gid
  (the unit's `SupplementaryGroups`, so the service can read the token folder); `systemctl is-active qf-approver` says
  `active`; `sudo -u qf-approver python3 /usr/local/lib/qf-approver/cli.py verify --log /var/lib/qf-approver/actions.log`
  prints `ok <n> lines`. The setup's test request is logged as figure `setup-proof`, wrapper `qf-approver-setup`.

#### Undo

`sudo bash /opt/proj/Uncle-J-s-Refinery/scripts/qf_approver/deploy/qf-approver-setup.sh --undo`. It stops and
disables the unit, removes it, copies `actions.log` to `~/qf-drop/stage3/qf-approver-actions.<time>.log` (stops
without removing anything if the copy's sha256 differs), moves `~/qf-handoff` to
`~/qf-handoff-archive/<time>` (as bill, seal kept) with a `<time>.sha256` manifest beside it that is checked after the
move. The archive is listed in `config/invention-roots.txt` and `config/action-guard-roots.txt`, so it is guarded like
`~/qf-handoff`: never move copies to an unguarded path (q80: the new
chain has no approval rows for old copies, so the nightly check would call each "not approved"), removes the log, lock and the four code files, removes
the folders if empty (it lists and keeps any it didn't make), then deletes the `qf-approver` user and the
`qf-approver-clients` group. It keeps `/etc/qf-approver/bot-token` and `chat-id`, so a re-install needs no new bot;
setup gives them to the new qf-approver group. To retire the bot for good: `sudo rm /etc/qf-approver/bot-token
/etc/qf-approver/chat-id && sudo rmdir /etc/qf-approver`, then send `/deletebot` to `@BotFather` in Telegram. To stop
approvals without uninstalling, delete just those two files and `sudo systemctl restart qf-approver`: every send and
spend is then denied.

To archive only the handoff copies (for example after a reinstall that ran before q80), pause qf-send, then:
`sudo bash /opt/proj/Uncle-J-s-Refinery/scripts/qf_approver/deploy/qf-approver-setup.sh --archive-handoff`.
By hand, as bill (William, not an agent: the guards block agents from both paths): `mkdir -p -m 0700 ~/qf-handoff-archive`,
`cd ~/qf-handoff && find . -type f -print0 | sort -z | xargs -0 -r sha256sum > ~/qf-handoff-archive/<time>.sha256`,
then `mv -T ~/qf-handoff ~/qf-handoff-archive/<time>`, then `cd ~/qf-handoff-archive/<time> && sha256sum -c ../<time>.sha256`.
To undo it: `mv -T ~/qf-handoff-archive/<time> ~/qf-handoff`.

By hand: `sudo systemctl disable --now qf-approver`, `sudo rm /etc/systemd/system/qf-approver.service`,
`sudo systemctl daemon-reload`, copy the log out with `sudo install -o bill -g bill -m 0600 /var/lib/qf-approver/actions.log ~/qf-drop/stage3/`,
`sudo rm -r /var/lib/qf-approver /usr/local/lib/qf-approver`, `sudo rmdir /etc/qf-approver`, `sudo userdel qf-approver`,
`sudo groupdel qf-approver-clients`. Check: `systemctl status qf-approver` says could not be found; `id qf-approver`
says no such user.

For the scratch run, stop the process and delete the scratch folder.

## QF action wrappers

`scripts/qf_approver/send.py` (qf-send) and `scripts/qf_approver/spend.py` (qf-spend) are the only way an
anatomy-lab figure leaves the lab or money is committed (QF Stage 3, item 3.5). Each call makes exactly one request
to the approval service (see "QF approval service") and waits up to 16 minutes for William's answer.

- `qf-send FIGURE SHA12 DEST`: sends only `/opt/proj/anatomy-lab/approved/FIGURE/SHA12/` (the approved copy in the repo (`--repo`, default the current
  folder)). Nothing else is ever sent: with no approved copy it prints `no approved copy` and asks nothing. It copies
  the files into a staging folder first and hashes that copy, so what William approves is exactly what lands. If the
  hash doesn't start with SHA12, it prints `approved copy changed` and asks nothing. On `approved` the copy moves in
  one rename to `~/qf-handoff/DEST/FIGURE/SHA12/` (files 0444, folder 0555); otherwise nothing is left and it exits 1.
- `qf-spend FIGURE USD WHAT`: records William's decision on a spend. It pays nothing; William pays by hand after
  `approved`. Over the cap it's denied without asking.
- `~/qf-handoff` may hold invention figures, so it's an invention-guard root and an action-guard root
  (`config/invention-roots.txt`, `config/action-guard-roots.txt`): no Claude session can read it or send from it.
  William opens handoff copies himself, outside Claude.

### Runbook

#### Get inputs

The approval service installed and running (`/run/qf-approver/approver.sock`), the bot set up, a new login so
`bill` is in qf-approver-clients, and an approved copy at `/opt/proj/anatomy-lab/approved/FIGURE/SHA12/`.

#### Install

Nothing to install: run `scripts/qf_approver/send.py` and `scripts/qf_approver/spend.py` from the Refinery checkout, e.g.
`python3 /opt/proj/Uncle-J-s-Refinery/scripts/qf_approver/send.py memweave a3f09c21be47 attorney --repo /opt/proj/anatomy-lab`.
The guard roots go live when the Refinery main checkout has this change.

#### Configure

- `--repo` (default: current folder), `--socket` (default `/run/qf-approver/approver.sock`).
- qf-send `--handoff` (default `~/qf-handoff`); DEST is `patentengine` or `attorney`.
- The invention flag comes from the figure's `SOURCE.md` under `/opt/proj/anatomy-lab/figures/FIGURE/` or
  `/opt/proj/anatomy-lab/inventions/FIGURE/` (a line `invention: yes`).

#### Verify

- `python3 -m pytest -q tests/test_qf_wrappers.py tests/test_invention_guard.py tests/test_action_guard.py` passes.
- Exit codes: 0 only on `approved`; 1 on denied, blocked, a service error, no approved copy or a changed copy;
  2 on bad arguments.
- Live proof rows (after setup): one send denied with `/deny`, one approved; one spend over the cap denied, one $0
  spend approved. Each is a line in `/var/lib/qf-approver/actions.log`; check with
  `sudo -u qf-approver python3 /usr/local/lib/qf-approver/cli.py summary --log /var/lib/qf-approver/actions.log`.

#### Undo

A denied or failed call leaves nothing. To withdraw an approved handoff, William deletes
`~/qf-handoff/DEST/FIGURE/SHA12/` by hand (`chmod -R u+w` first; the files are read-only). The action-log line stays,
as it should. To stop all sends, stop the service: `sudo systemctl stop qf-approver` (every call then fails).

## QF approved snapshots

`scripts/qf_approver/approve.py snapshot FIGURE` (code in `scripts/qf_approver/snapshot.py`) turns a checked figure
into a sealed snapshot that qf-send can send (QF Stage 3, item 3.5). "Approved" means checked, not just copied:

- The PR that last changed the figure on anatomy-lab main must be merged.
- On that PR's head, the newest "QF figure / figure (pull_request)" and "QF recheck / recheck (pull_request)"
  statuses must be `success` **and** made by Actions: an empty creator and a target_url pointing at one of the
  repo's own Actions runs. A status POSTed with a user token carries that user as its creator (checked 12-12 on a canary),
  and a token POST can set any target_url, so both are required.
- The figure's folder on main must be the same tree as on that PR head (no edit after the check).

It copies the figure's tracked files from main (`git archive`) into a new snapshot folder under
`/opt/proj/anatomy-lab/approved/FIGURE/` and prints the folder name, SHA12, which is the first 12 hex of the same manifest hash qf-send
checks. The folder is created with `mkdir`, so an existing one is never replaced ("already approved"). Files are
written with O_EXCL and sealed 0444/0555. A failure part-way removes the folder this run made. Snapshots are
invention-guard roots for every figure: no Claude session can read them; only qf-send does, as a program.
A figure that changes after approval doesn't touch its old snapshot: sending the old SHA12 is still allowed, on
purpose (it's the sealed copy William approved). Approving the new version makes a new SHA12.

### Runbook

#### Get inputs

anatomy-lab cloned at `/opt/proj/anatomy-lab` with `origin` on Gitea, a Gitea token (`GITEA_TOKEN` or the git
credential helper), and a merged figure PR with both QF statuses green.

#### Install

Nothing to install. Run `scripts/qf_approver/approve.py` from the Refinery checkout:
`python3 /opt/proj/Uncle-J-s-Refinery/scripts/qf_approver/approve.py snapshot memweave`.

#### Configure

- `--repo` (default `/opt/proj/anatomy-lab`), `--remote` (default `origin`), `--gitea` (default
  `https://gitea.home.arpa`), `--slug` (default: the bill account's anatomy-lab repo, owner/name).
- The required contexts are `CONTEXTS` in `scripts/qf_approver/snapshot.py`.

#### Verify

- `python3 -m pytest -q tests/test_qf_approve_snapshot.py tests/test_invention_guard.py tests/test_action_guard.py`
  passes. The guard tests use the shipped config and real hook payloads: a Read of an approved snapshot is denied,
  and running qf-send or `scripts/qf_approver/approve.py` snapshot from an anatomy-lab session is allowed.
- Exit 0 prints SHA12. Exit 1 prints `refused: <reason>` and writes nothing. If every figure is refused with
  "gate PASS not from CI", check whether a Gitea upgrade changed how Actions statuses show their creator.

#### Undo

William deletes a snapshot by hand: `chmod -R u+w` on the snapshot folder, then remove it. A snapshot already sent
stays in `~/qf-handoff` and in the action log.

## Invention guard

`hooks/guardrails/invention-guard.py` keeps Claude out of anatomy-lab's invention folders (QF Stage 3, item 3.2b;
William 2026-12-10: invention figures are local only). It runs before every tool call and denies any call whose
path-bearing input reaches a folder listed in `config/invention-roots.txt`. `scripts/invention_guard_bench.py`
replays real tool calls through it to count denies by rule and measure latency.

### Runbook

#### Get inputs

- The protected folders: `config/invention-roots.txt`, one absolute path per line (a path segment may be a glob).
- For the bench: Claude Code transcripts under `~/.claude/projects/*/*.jsonl`.

#### Install

`./install.sh` (section 5b2) and `just doctor --fix --check invention-guard` both run
`scripts/invention_guard_install.py install`. It symlinks the hook to `~/.claude/hooks/guardrails/invention-guard.py`
and adds one PreToolUse entry (matcher `*`, timeout 10 s) to `~/.claude/settings.json`. It is idempotent. It never
deletes a regular file at the link path (it reports `blocked`) and leaves unreadable settings or settings with
invalid hook structure untouched (it reports `unreadable`). Restart Claude Code to load the hook.

By hand:

1. Back up the settings: `cp -p ~/.claude/settings.json ~/.claude/settings.json.bak-invention-guard`
2. Create the folder: `mkdir -p ~/.claude/hooks/guardrails`
3. If `~/.claude/hooks/guardrails/invention-guard.py` exists and isn't a symlink, look at it and move it aside first.
4. Link the hook: `ln -sfn "$PWD/hooks/guardrails/invention-guard.py" ~/.claude/hooks/guardrails/invention-guard.py`
   (run from the stack checkout).
5. Add the entry under `hooks.PreToolUse`: `{"matcher": "*", "hooks": [{"type": "command", "timeout": 10,
   "command": "[ -f \"$HOME/.config/uj-guards/disabled/invention-guard\" ] && exit 0; python3
   /home/<you>/.claude/hooks/guardrails/invention-guard.py"}]}` (the command is one line).
6. Check: `python3 scripts/invention_guard_install.py check` prints `installed`.

`just doctor` reports a missing symlink or entry as a migration, so a lost install heals with `--fix`.

#### Configure

Add or remove protected folders in `config/invention-roots.txt` and commit. A missing or unreadable file makes
the hook deny any call that mentions anatomy-lab. A recursive search from a parent folder passes only when the
command itself excludes inventions, e.g. `find /opt/proj -name x -not -path '*/inventions/*'` or
`grep -r --exclude-dir=inventions x /opt/proj`.

Two limits to know:

- The `INVENTION_ROOTS_FILE` environment variable points the hook at another roots file. It exists for the tests.
  Setting it when Claude Code starts weakens the guard no more than the off-switch file does: both need the
  same access to William's session.
- `UJ_GUARD_INSTALL_ALLOW_WORKTREE=1` exists only for tests in linked worktrees.
  Setting it during a real install can point the global hook into a removable worktree.
  Deleting that worktree then breaks Claude Code tool calls. Run the installer and doctor from the main checkout.
- A dangling symlink makes `python3` exit 2, which Claude Code treats as a block. This denies every tool call
  (fails closed) until the install is fixed or the hook is switched off. Claude Code treats a Python startup
  failure that exits 1, such as a broken standard-library import, as allow. `just doctor` reports a dangling symlink.

#### Verify

- `python3 -m pytest -q tests/test_invention_guard.py tests/test_doctor_invention_guard.py` passes.
- `just doctor --check invention-guard` prints `OK  invention-guard symlinked and in PreToolUse`.
- `python3 scripts/invention_guard_bench.py --days 7` reports 0 denies for R1-R4 on ordinary work, and only
  intended R5 denies (recursive searches without an exclusion); subprocess p95 stays under 50 ms.
- Live: a Read of a file inside one of the protected folders is denied with a reason that starts `invention-guard R`.

#### Undo

Create the off-switch file named `invention-guard` in the guards' disabled folder (see
[Guard off switches](#guard-off-switches)) to stop it at once, or remove the PreToolUse entry whose command ends in
`guardrails/invention-guard.py` from `~/.claude/settings.json` and delete the symlink.

## Action guard

`hooks/guardrails/action-guard.py` stops Claude sessions working in anatomy-lab from publishing, sending,
uploading or printing, and stops any session from overwriting an approved sheet (QF Stage 3, item 3.5). It runs
before every tool call and is content-blind: it decides on the tool name, the working directory and paths,
never on free text. `scripts/action_guard_bench.py` replays real tool calls through it and counts denies.

A **lab session** is a call whose working directory is inside a root in `config/action-guard-roots.txt`, or a
Bash command that `cd`s or `pushd`s into one or runs `git -C` on one.

| Rule | Where | Denies |
|---|---|---|
| A1 | every session | any call naming `publish.mjs` (Anatomy's public-gallery publisher), even to read it |
| A2 | lab sessions | artifact and claude.ai connector tools (Gmail, Drive, Docs, Calendar), WebFetch, WebSearch, RemoteTrigger, the off-machine delegate tools |
| A3 | lab sessions, Bash | `gh`, `rclone`, `ssh`, `scp`, `sftp`, `ftp`, `nc`, `ncat`, `socat`, mail tools, `lp`, `lpr`, slicer CLIs; curl/wget uploads or non-GET methods unless every URL's host is in the push-hosts file; rsync to a remote host; `git push` to a URL, with `--mirror`, `--repo`, `--receive-pack` or `--exec`, or to a remote whose host isn't in the push-hosts file; `git remote add` / `set-url`; anything that points git somewhere else for a call: `git -c` / `--config-env` with a `remote.*`, `url.*`, `include.*`, `includeIf.*`, `*insteadOf` or `core.sshCommand` key, a `git config` write to those keys, or a `GIT_CONFIG*` / `GIT_SSH*` variable; a shell reading commands from stdin (`… \| sh`, `bash <<EOF`) |
| A4 | every session | Write/Edit, or a shell command other than a read-only one, that touches the folder named approved directly under a lab root |

A malformed call, an unreadable roots file or an internal error denies. A command `shlex` can't parse
(unbalanced quotes) is checked word by word instead of being denied. Commands hidden in `sh`/`bash`/`dash`/`zsh`/
`ksh -c` (also `-lc`, `-ec`), `eval`, `xargs` and `find -exec`/`-execdir`/`-ok` are unpacked and checked by every
rule, four levels deep; deeper nesting is denied.

### Runbook

#### Get inputs

- The lab roots: `config/action-guard-roots.txt`, one absolute path per line (a segment may be a glob).
- The push hosts: `~/.config/uj-guards/action-guard-push-hosts`, one `host` or `host:port` per line (the Gitea
  server). Not tracked: it names a host on the home network.

#### Install

`./install.sh` (section 5b3) and `just doctor --fix --check action-guard` both run
`python3 scripts/action_guard_install.py install`. If the symlink or PreToolUse entry goes missing,
`just doctor` reports a migration.

The installer symlinks the hook to `~/.claude/hooks/guardrails/action-guard.py`,
adds one PreToolUse entry (matcher `*`) to `~/.claude/settings.json`, and writes the push-hosts file from this
checkout's `origin` URL if the file doesn't exist. It's idempotent, never deletes a regular file at the link path
(`blocked`) and leaves unreadable settings alone (`unreadable`). Restart Claude Code to load the hook.

By hand:

1. Back up the settings: `cp -p ~/.claude/settings.json ~/.claude/settings.json.bak-action-guard`
2. Create the folder: `mkdir -p ~/.claude/hooks/guardrails ~/.config/uj-guards`
3. If `~/.claude/hooks/guardrails/action-guard.py` exists and isn't a symlink, look at it and move it aside first.
4. Link the hook (from the stack checkout):
   `ln -sfn "$PWD/hooks/guardrails/action-guard.py" ~/.claude/hooks/guardrails/action-guard.py`
5. Write the push host, the `host:port` part of `git remote get-url origin`:
   `git remote get-url origin | sed -E 's#^[a-z]+://([^@/]*@)?([^/]+).*#\2#' > ~/.config/uj-guards/action-guard-push-hosts`
6. Add the entry under `hooks.PreToolUse`: `{"matcher": "*", "hooks": [{"type": "command", "timeout": 10,
   "command": "[ -f \"$HOME/.config/uj-guards/disabled/action-guard\" ] && exit 0; python3
   /home/<you>/.claude/hooks/guardrails/action-guard.py"}]}` (the command is one line).
7. Check: `python3 scripts/action_guard_install.py check` prints `installed`.

#### Configure

Edit `config/action-guard-roots.txt` to change which folders count as the lab, and commit. Add a line to the
push-hosts file to allow pushes and API uploads to another host. From a lab session, open PRs with
`scripts/gitea_pr.py`. A curl whose URL comes from a shell variable is denied, because the hook can't see the
value.

Limits: the hook reads tool-call inputs only. It narrows the paths an agent takes by habit; it isn't a sandbox,
so don't read A1, A3 or A4 as complete. These all get past it (checked 2026-12-12):

- an upload from inside an interpreter, e.g. `python3 -c "...urlopen(url, data=...)"` (A3);
- a write from inside an interpreter, e.g. `python3 -c "open('approved/x', 'w')..."` (A4);
- the publisher under another spelling, e.g. `node ./pub*.mjs` (A1: the shell expands the glob after the hook ran);
- a URL or path built at run time (`$(…)`, variables), or a script file (`bash x.sh`) that does any of the above.

The real controls for these are outside the model: invention figures can't be read at all (invention guard), and
the approval service (3.5 step 1b) owns the action log. `ACTION_GUARD_ROOTS_FILE` and
`ACTION_GUARD_PUSH_HOSTS_FILE` exist for the tests.
`UJ_GUARD_INSTALL_ALLOW_WORKTREE=1` exists only for tests in linked worktrees.
Setting it during a real install can point the global hook into a removable worktree.
Deleting that worktree then breaks Claude Code tool calls. Run the installer and doctor from the main checkout.

#### Verify

- `python3 -m pytest -q tests/test_action_guard.py tests/test_action_guard_install.py` passes.
- `ACTION_GUARD_PUSH_HOSTS_FILE=<the push-hosts file> python3 scripts/action_guard_bench.py --days 7` shows no
  `parse` denies and only intended A1/A3 denies (12-12: 19,035 calls, 7 denies: 3 A1 reads of the publisher,
  4 A3 curl uploads to a URL held in a shell variable).
- Live: from a lab session, `WebFetch` of any page is denied with a reason that starts `action-guard A2`.

#### Undo

To stop it at once, create the off-switch file named `action-guard` in the guards' disabled folder (see
[Guard off switches](#guard-off-switches)).

To remove it: `python3 scripts/action_guard_install.py uninstall` prints `removed`. It deletes every PreToolUse
entry whose command contains `guardrails/action-guard.py` and the symlink, keeps the rest of `settings.json` and its
mode, and leaves the push-hosts file. It refuses (`blocked`) if a regular file sits at the link path.

By hand:

1. Back up the settings: `cp -p ~/.claude/settings.json ~/.claude/settings.json.bak-action-guard-undo`
2. In `~/.claude/settings.json`, delete the `hooks.PreToolUse` entry whose command ends in
   `guardrails/action-guard.py` (delete its group too if that leaves the group empty).
3. Delete the symlink: `rm ~/.claude/hooks/guardrails/action-guard.py`
4. Check: `python3 scripts/action_guard_install.py check` prints `missing`. Restart Claude Code.

## Repo hygiene check

`just hygiene` runs `scripts/repo_hygiene.py`, which checks the hygiene rows of the software checklist
(`docs/ENGINEERING-BAR.md`) on local checkouts: licence or private notice, README, changelog, a build+test
command, lint, CI with a test step, secret scanning and `--version`. It is offline and read-only: it reads
files and runs `git ls-files`, nothing else.

### Runbook

**Get inputs:** local git checkouts, by default every direct child of `/opt/proj` whose `.git` is a folder
(worktrees are skipped). No network, credentials or model are needed.

**Install:** nothing to install. `scripts/repo_hygiene.py` is standard-library Python 3.11+ and the `hygiene`
recipe in the justfile runs it.

**Configure:** `--root` picks the folder to scan (default `/opt/proj`); `just hygiene PATH...` checks only the
named repos; `--json` prints machine-readable results; `--strict` exits 1 if any check fails, for a CI or cron
gate. What counts for each row lives in one function per row and in `tests/test_repo_hygiene.py`; change a
rule's test first.

**Verify:** `python3 -m pytest -q tests/test_repo_hygiene.py` passes; `just hygiene --version` prints
`repo_hygiene 1.0`; `just hygiene /opt/proj/Uncle-J-s-Refinery` shows PASS for S1, S4, S5, S7, T8, B2 and B4;
`just hygiene /no/such/path` prints `repo_hygiene: /no/such/path: not a git repository` and exits 2.

**Undo:** it writes nothing, so a run needs no undo. To remove the tool, delete `scripts/repo_hygiene.py`,
`tests/test_repo_hygiene.py` and the `hygiene` recipe in a PR.

## Invention pre-push hook

anatomy-lab has a Gitea push mirror that copies every pushed ref to an outside host on each push, before any CI
runs. `hooks/git/invention-prepush.py` is a git pre-push hook that refuses the push while a mirror is listed in
`.quality/mirrors.txt` and the push brings invention content: anything under the top-level `inventions/`, or a
`SOURCE.md` with an `invention: yes` line, in the pushed tip or in any commit the remote doesn't have yet (QF f26).
A mirror counts if the pushed commit's `mirrors.txt` lists one or the remote main's copy (as last fetched) does,
so a branch can't switch it off by emptying the file. It prints the ref and the first path, never file contents.
Any error refuses the push. The figure gate's mirror backstop catches what gets past it, after the fact.

Residual: a push with `git push --no-verify`, or from a clone without the hook, isn't checked. The order that
makes this safe: step 1 of any invention work is that the manager removes the push mirror and empties
`mirrors.txt` by break-glass.

### Runbook

`scripts/invention_prepush_install.py` manages the hook.

#### Get inputs

The anatomy-lab checkout and any worktree of it (they share one hooks folder, the common git dir).

#### Install

`python3 scripts/invention_prepush_install.py install /opt/proj/anatomy-lab` symlinks
`<common git dir>/hooks/pre-push` to this checkout's hook and prints `<path>: installed`. It changes nothing and
prints `blocked` if another pre-push hook is already there, or `hookspath` if the repo sets `core.hooksPath`.

By hand:

1. `cd /opt/proj/anatomy-lab && git rev-parse --git-common-dir` (usually `.git`).
2. Check nothing is there yet: `ls -l .git/hooks/pre-push` should say "No such file".
3. `ln -s /opt/proj/Uncle-J-s-Refinery/hooks/git/invention-prepush.py .git/hooks/pre-push`

#### Configure

`.quality/mirrors.txt` in anatomy-lab, one push mirror per line; blank lines and `#` lines don't count. It's a
protected path, so it changes only by break-glass. Empty it in the same break-glass that removes the mirror.

#### Verify

- `python3 -m pytest -q tests/test_invention_prepush.py` passes.
- `python3 scripts/invention_prepush_install.py check /opt/proj/anatomy-lab` prints `installed`.
- Live, with a mirror listed: a branch adding a file under `inventions/` is refused with `invention-prepush: push
  refused` and the path; nothing reaches the remote.

#### Undo

`python3 scripts/invention_prepush_install.py uninstall /opt/proj/anatomy-lab` removes only our symlink. By hand:
`rm /opt/proj/anatomy-lab/.git/hooks/pre-push` after checking with `ls -l` that it points at `invention-prepush.py`.

## Git pre-push hook for push tests

The Claude PreToolUse `push-runs-tests` gate never sees pushes from scripts.
The Git pre-push hook `scripts/git_prepush_tests.py` runs `scripts/preflight_push_tests.py` for those pushes.

Deletions and commits the remote already has need no tests.
Any other pushed commit must be the checked-out `HEAD`.
A pass on a clean `HEAD` leaves a stamp, `preflight-push-tests.ok`, in the Git directory (`git rev-parse --git-dir`).
The second run for the same clean `HEAD` ends immediately.

### Runbook

#### Get inputs

Start at the repo root. Check for an existing hook with `ls -l .git/hooks/pre-push`.

#### Install

`./install.sh` links the repo's `pre-push` hook to `scripts/git_prepush_tests.py`.
It keeps any different pre-push hook and prints a warning.

To install by hand, run this from the repo root, only if the `ls -l` above found no `pre-push` hook.

`ln -sT "$PWD/scripts/git_prepush_tests.py" .git/hooks/pre-push`

#### Configure

No configuration is required. `PREFLIGHT_PUSH_BUDGET` sets the time limit for
`scripts/preflight_push_tests.py` in seconds. The default is 90.

#### Verify

- `ls -l .git/hooks/pre-push` shows the symlink to `scripts/git_prepush_tests.py`.
- If a selected test fails, the hook refuses the push and prints the tail of the pytest output to stderr.

#### Undo

Run `readlink .git/hooks/pre-push`. Run `rm .git/hooks/pre-push` only if the symlink points to
`scripts/git_prepush_tests.py`.

To bypass the hook for one push, run `git push --no-verify`. Say why in the PR.

## Project retirement

`docs/RETIREMENT.md` is the checklist for retiring a project: crons, timers and units, tokens, HANDOFF, the
memweave note and archiving the Gitea repo, with a by-hand command for each step and the undo.

### Runbook

#### Get inputs

The project's checkout directory. For the Gitea check, a token from the Git credential helper (the same one
`scripts/gitea_pr.py` uses); without it the repo step says `UNKNOWN`.

#### Install

Nothing to install: `just retire /opt/proj/<project>` runs `scripts/retire_check.py --check`, a read-only dry
run. There is no apply mode.

#### Configure

- `--name` sets the project name used for matching when the directory name isn't the project's name.
- `--no-forge` skips the Gitea archived check.

#### Verify

Each step prints `DONE`, `TODO`, `MANUAL` or `UNKNOWN`. Exit 0 means nothing is `TODO`; exit 1 means work is
left; exit 2 is a bad argument. Tokens always print `MANUAL`: check them by hand. Matching crontab and unit
lines are named by line number or unit name, never quoted.

#### Undo

The check writes nothing, so there is nothing to undo. To undo a retirement, follow the undo in
`docs/RETIREMENT.md`.

## QF review ledger counts (weekly digest feed)

The Stage 2 review quota ledger (`/var/lib/ci-qfgate/qf-review/review-quota.jsonl`) sits in ci-qfgate's 0700 folder,
so bill's processes can neither read it nor write to it. Nothing reads it for the digest. Instead, each time
`review.py` appends a ledger entry and the fsync succeeds, it prints one line to stderr, which lands in the gate job's
log: `QF-COUNT v1 gate=<design|adversarial> reviewer=<local|cloud>`. The line is one of four constants, so no repo, PR,
head or model ever reaches the log. The weekly digest's "Stage 2 review calls" row lists the QF review gate jobs of the
week through the Gitea API with bill's token. It reads each job's log (at most 200 jobs and 4 MiB a log) and counts a
line only if it's in the output of the step that runs `review.py` and matches the grammar exactly.

- If an API call fails, or a cap is hit, the row says "counts unavailable" with a note. It never shows a zero.
- A repo starts counting only after its `.quality/review/review.py` is re-copied from
  `docs/quality-framework/stage2/review/review.py`. Its start date sits in `config/qf-review-repos.txt`, and the row says
  "counts from <date>". Before any repo starts, it says "counts not started".

Integrity is advisory. A compromised ci-qfgate account, or an edit to a repo's base-branch judge or workflow (both
protected paths), could skew the counts. The ledger's confidentiality doesn't depend on any of this. Gate runs come from
Gitea commit statuses for the repos and contexts in `config/qf-gate-contexts.txt`.

### Runbook

#### Get inputs

- The gated repo, and its `.quality/review/review.py` re-copied from the template. `.quality/**` is protected, so
  the copy lands by break-glass.
- No root, sudo, unit or timer is involved.

#### Install

1. Re-copy the judge: `cp docs/quality-framework/stage2/review/review.py <repo>/.quality/review/review.py` in a PR to
   that repo, merged by break-glass.
2. In this repo, set that repo's line in `config/qf-review-repos.txt` to `owner/repo<TAB>from=<merge date>`.

#### Configure

- `config/qf-review-repos.txt`: one `owner/repo<TAB>from=YYYY-MM-DD` line per gated repo.
- Gate runs: add `owner/repo<TAB>context pattern` lines to `config/qf-gate-contexts.txt`.
- `QF_DIGEST_GITEA_URL` and `QF_DIGEST_GITEA_TOKEN` override the Gitea URL and token. Otherwise the URL comes from the
  checkout's origin and the token from `git credential fill`.

#### Verify

- A gate job log shows the line. CLI: `curl -s -H "Authorization: token <token>" <gitea>/api/v1/repos/<owner/repo>/actions/jobs/<id>/logs | grep QF-COUNT`.
  Browser: open the job in the repo's Actions tab and expand the review step. There's one line per reviewer call.
- `cat /var/lib/ci-qfgate/qf-review/review-quota.jsonl` as bill must still fail with permission denied.
- `python3 scripts/qf_weekly_digest.py --week <this week>` shows "Stage 2 review calls | N local, M cloud (counts from
  <date>; …)" and one "Gate runs (owner/repo)" row per gated repo.

#### Undo

Revert the PR that added the print, or delete the repo's line in `config/qf-review-repos.txt`. The row then goes back
to "counts not started". The ledger is never touched.

## qfmc

`qfmc` asks for two `bill` TOTP codes on `/dev/tty`—one at the start and one at the end—because Gitea's Basic-auth 2FA codes are single-use per request and `/api/v1/users/{u}/tokens` accepts Basic auth only. The first code mints a short-lived in-memory session token (`qfmc-session-<stamp>`, scopes `write:admin`, `write:repository`, `read:user`) used for all `bill` API calls, and the second code deletes it (press Enter at either prompt if 2FA is off or to skip cleanup). If cleanup is skipped or fails, delete the token by hand in Gitea (`Settings > Applications > Access Tokens > delete <name>`) or with `curl -u bill -H 'X-Gitea-OTP: <code>' -X DELETE <URL>/api/v1/users/bill/tokens/<name>`.
