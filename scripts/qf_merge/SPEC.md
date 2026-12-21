# qf-merger: the runner's merge account (QF Stage 1, item MC)

Approved: PLAN.md "Merge credential" (William 2026-12-16 19:08); design GO by the QF manager 2026-12-17.
After cutover no session can read a merge credential. `qf-merger` is a non-admin Gitea user, write collaborator on
the governed repos only. Its token sits in `/var/lib/ci-qfgate/merge/token` (0600, owner `ci-qfgate`, dir 0700).
`qf_merge.py` runs every 2 minutes as Unix user `ci-qfgate` (systemd service + timer, outside any job container)
and merges PRs whose gates passed. Threat model: `agent` must never read the token. `bill` can read it via sudo
until X5 removes NOPASSWD, which is accepted. PR code never runs in this process.

## qf_merge.py (stdlib only, `/usr/bin/python3 -I -S` compatible, no third-party imports)
Config via constants plus env overrides for tests: GITEA base URL, token path, state dir
(`/var/lib/ci-qfgate/merge`), repo list file, contexts file.
- Repo list: the governed list (same format as config/qf-drift-repos.txt: one `owner/name` or `name` per line,
  `#` comments). Bare names mean owner `bill`. The deploy copies a pinned list next to the script; the merger never
  reads a PR's files from disk.
- Required contexts: `status_check_contexts` from the protection rule of the repo's default branch
  (read from the Branch object `GET /repos/{o}/{r}/branches/{default}`, which a write collaborator may read;
  `/branch_protections` needs repo admin and answers qf-merger 403 on Gitea 28.4.0), used only when `enable_status_check` is true, plus any per-repo
  extras from `config/qf-gate-contexts.txt` (same format and glob matching). An unprotected default branch is
  SKIPPED ("no <branch> protection"). An empty combined set (2A, X3/X5 2026-12-18; held for William's decision) merges
  only when every latest status on the head is `success` (else "no required gates: <context> <state>"); a head
  with no status at all must have PR `updated_at` at least QUIET_MINUTES (15) old (else "no required gates: quiet
  period"). The tier rules below still apply: a critical repo needs bill's approval on the head either way.
Order of checks each run:
1. If `<state>/STOP` exists: log "STOP file present" and exit 0 before reading the token.
2. Token file: must be a regular file, owner = the running uid, mode & 0o077 == 0, opened with O_NOFOLLOW;
   else exit 2. The token is never printed or logged; any exception text is scrubbed of it.
3. flock on `<state>/lock` (non-blocking; if held, exit 0 "previous run still active").
4. For each repo, list open PRs (paginate). For each PR, skip with a logged reason unless ALL of:
   - base branch is the repo's default branch, and `<state>/branches.json` (written by qfmc after it verified the
     branch's rule) names that branch; a repo missing from the file is skipped, and only without any
     file does every repo count as `main` (q172);
   - head repo is the same repo as base (no forks);
   - not a draft / WIP title (`WIP:`, `[WIP]`), no label named `hold` (case-insensitive) and title does not start
     with a `[hold…]` bracket (`[hold]`, `[hold until X]`, `[HOLD: …]`; case-insensitive, word boundary after
     `hold`, so `[holder]` is not a hold);
   - `mergeable` is true;
   - every required context for the repo is `success` on the PR head sha (combined status API, look at each
     context's latest state; a missing context is a skip);
   - tier: read `.quality/tier` from the BASE branch (the default branch) via the contents API (never from the PR). First
     non-comment token is the tier. Missing file or unknown value = `critical`. For `critical`: require at least
     one APPROVED review by `bill` whose commit_id == head sha and no later REQUEST_CHANGES by bill; else skip.
     `sketch` and `tool` need no approval.
5. Merge: POST /repos/{o}/{r}/pulls/{n}/merge with {"Do":"merge","head_commit_id": <sha checked>,
   "delete_branch_after_merge": false}. Treat any non-2xx as "refused" (log status code and Gitea's message,
   skip the same head for 24 hours). 405/409 from protected files is the expected refusal for workflow/.quality PRs.
6. At most MAX_MERGES_PER_RUN = 3 merges per run (attempts that Gitea refuses count too).
7. A skipped PR that is not held or a draft and has been seen mergeable and green for 3 days gets one extra line per
   day, "stuck: mergeable and green for 3 days, skip <reason>" (`stuck.json` keeps the clock; q172). A fault in this
   check is logged and never stops a merge.
Logging: one line per PR decision, `ISO8601 repo#n sha12 tier action reason`, to stdout (journal) and appended to
`<state>/merge.log`. Exit 0 when the run completed, 1 when any API call failed unexpectedly, 2 on config/token error.
HTTP: urllib, timeout 20 s, token in `Authorization: token ...` header only, no redirects followed.

## Deploy files (scripts/qf_merge/deploy/)
- `qf-merge.service`: Type=oneshot, User=ci-qfgate, Group=ci-qfgate, ExecStart=/usr/bin/python3 -I -S
  /var/lib/ci-qfgate/merge/qf_merge.py, NoNewPrivileges=yes, ProtectSystem=strict, ReadWritePaths=
  /var/lib/ci-qfgate/merge, ProtectHome=yes, PrivateTmp=yes, UMask=0077.
- `qf-merge.timer`: OnBootSec=2min, OnUnitActiveSec=2min, Persistent=false.

## Bootstrap: scripts/qf_merge/qfmc.py (William runs it through a hash-pinned bash wrapper ~/qfmc, as bill, with sudo)
Steps, each idempotent, all output free of secrets:
1. Hidden prompt (getpass from /dev/tty) for bill's Gitea password; verify with GET /user (must be bill, admin).
2. Create user `qf-merger` via admin API if absent (random 32-byte password from `secrets`, must_change_password
   false, visibility private, email `qf-merger@localhost.invalid`). If it exists, require it is not admin.
3. Mint a token named `qf-merge-<UTC stamp>` with scope `write:repository` using qf-merger's basic auth. If the user
   already existed (password unknown), set a fresh random password via the admin edit API first. The password
   lives only in memory.
4. Write the token: `sudo install -d -o ci-qfgate -g ci-qfgate -m 0700 /var/lib/ci-qfgate/merge`, then
   `sudo install -o ci-qfgate -g ci-qfgate -m 0600 /dev/stdin /var/lib/ci-qfgate/merge/token` with the token on stdin.
   Also install qf_merge.py, the repo list and contexts file (0644 root, dir stays 0700 ci-qfgate) and the units
   into /etc/systemd/system (0644 root).
5. Add qf-merger as `write` collaborator on each governed repo.
6. Branch protection on each governed repo's default branch (not `main`: only with a rule of the branch's own name that
   has `protected_file_patterns`, else "not applicable"): turn the merge whitelist on and add `qf-merger` to
   merge_whitelist_usernames (keep `bill`). Change nothing else: read the rule, PATCH only the fields that differ, and
   print those before and after. The approval fields are never sent, on any tier (William, 2026-12-18): for critical
   repos the merge bot itself checks bill's approval on the exact head (qf_merge.py step 4), and
   `protected_file_patterns` holds protected files. Then read the rule back and fail if an approval field changed.
7. Real-Gitea protected-file test on `qf-canary/qf-restore-canary` BEFORE enabling the timer: as bill, create a
   branch `qfmc-probe-<stamp>` adding `.quality/qfmc-probe` and open a PR; set required statuses? (no: just call
   merge as qf-merger with head_commit_id) and expect a refusal (non-2xx); then a second probe PR touching
   `.gitea/workflows/qfmc-probe.yml` likewise. Close both PRs and delete the branches. If either merge SUCCEEDS:
   STOP, print "PROTECTED-FILE PROBE MERGED: do not enable", leave the timer off, exit 1.
8. `systemctl daemon-reload` and `systemctl enable --now qf-merge.timer`.
Subcommands: `apply` (default), `check` (read-only: user exists and not admin, token file owner/mode, collaborator
and whitelist state per repo, timer active, last 5 merge.log lines), `rollback` (disable timer, remove units,
delete qf-merger's tokens via admin API, remove qf-merger from whitelists and collaborators, move
`/var/lib/ci-qfgate/merge` to `/var/lib/ci-qfgate/merge-removed-<UTC stamp>` by renaming the whole
directory with `merge.log` and all other files intact).
Apply journals mutations in inventory.json and removes collaborator and merge whitelist access
for repositories dropped since the prior apply.
Wrapper markers in /home/bill/.local/state/quality-framework/william-run.log: `=== START QFMC <ts>` and
`=== DONE QFMC rc=<n> (<reason>) <ts>` (pattern: see the existing ~/qfat5 style: tee -a the log, set +x, ulimit -c 0).

## Tests (tests/test_qf_merge.py, tests/test_qfmc.py; no network)
Use an in-process fake Gitea (monkeypatch the HTTP function; no sockets needed). Cases:
STOP file exits before token read; bad token mode/owner/symlink exits 2; lock held exits 0; non-main base, fork,
draft, WIP, hold label, [hold] title, unmergeable, missing context, failing context, missing tier = critical
without bill approval (skip), critical with bill approval on an older sha (skip), critical with approval on head
(merge), tool tier merges, merge posts head_commit_id, Gitea refusal logged and counted, max 3 per run, repo without required gates skipped, token never appears in stdout/log/exception text.
qfmc: protection PATCH touches only the named fields; probe merge success => exit 1 and timer not enabled;
rollback never deletes merge.log; no secret in output.
