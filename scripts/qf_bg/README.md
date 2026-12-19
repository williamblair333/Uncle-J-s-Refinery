# qfbg: William's own-login break-glass

After X3 no stored credential can lift branch protection. Gitea 28.4.0 refuses every API merge of a PR that changes
`protected_file_patterns` with `405 Changed protected files`. That holds even for the site admin with an approval
on the head, proven on the real image 12-19. A protected-path PR therefore merges only when William runs this
with his own login.

## Use

1. A session opens the PR as agent-bot.
2. William clicks **Approve** in the Gitea web page. He can do this because he isn't the author.
3. William runs this, with the sha the session gives him:

```bash
bash ~/qfbg bill/<repo> <N> --head <40-hex head sha>
```

It prints a Gitea sign-in URL and asks your browser to open it. If no tab appears, open the URL yourself; it waits
5 minutes. Sign in with your security key and approve `qf-cli`. (Since 12-19 your Gitea account has WebAuthn keys,
and Gitea then refuses password logins for bill, so there is no password or TOTP prompt.) Then it:

1. Gets a 1-hour access token for that sign-in (OAuth2 with PKCE; `scripts/qf_merge/oauth_login.py`).
2. Runs `docs/quality-framework/break_glass.py` in its own process with that token. That file is unchanged and is
   compiled from the pinned bytes. break_glass relaxes the checks and protected files (never the approvals),
   merges the pinned head, restores the rule and verifies it. break_glass sends `token <x>`; Gitea 28.4.0 accepts an
   OAuth access token that way (tested on the real image).
3. Leaves nothing to delete: no token is minted. The access token expires 1 h after the sign-in.

`--head` is required. Without it, a push after William's Approve would be merged unreviewed. Only one qfbg runs at a
time (`~/.local/state/quality-framework/qfbg.lock`). Ctrl-C, SIGTERM and SIGHUP (a closed terminal) still run
break_glass's restore.

The token lives only in that process's memory, never in env, argv, a file or the git credential store.
`prctl(PR_SET_DUMPABLE, 0)` stops other processes of the same user (agent sessions) from reading it. The wrapper
fixes PATH to `/usr/sbin:/usr/bin:/sbin:/bin` and unsets `LD_PRELOAD`, `LD_LIBRARY_PATH`, `LD_AUDIT`, `BASH_ENV`,
`ENV` and `PYTHONPATH`/`PYTHONSTARTUP`/`PYTHONHOME`, so a fake binary in `~/.local/bin` never runs. Two limits
remain:
- Within its hour the token can't be deleted through the API. To cut it short: Gitea > Settings > Applications >
  Authorized OAuth2 Applications > Revoke next to `qf-cli` (the next run asks you to approve it again).
- `~/qfbg` is a file in bill's home a same-user process could replace, the same as `~/qfmc`.

Run it in a terminal you opened yourself. Check `sha256sum ~/qfbg` against the value the manager gives you if in doubt.

The run log `~/.local/state/quality-framework/william-run.log` gets `=== START QFBG` and `=== DONE QFBG rc=N`.
break_glass's own log entry and saved rule are under `~/.local/state/quality-framework/break-glass/`.

## Build (the manager)

From a clean, detached worktree at the merged commit:

```bash
umask 077
python3 scripts/qf_bg/make_qfbg.py > ~/qfbg.new && chmod 700 ~/qfbg.new && mv ~/qfbg.new ~/qfbg
```

The wrapper pins the checkout HEAD, its cleanliness and the sha256 of `break_glass.py`, `qfbg.py` and `qfmc.py`.
It reads each file once and passes those verified bytes to qfbg, so an edit to the working tree after the build
never runs with William's token. A changed file makes it refuse with `QFBG checkout mismatch` before any prompt.
Any change to `break_glass.py` means a rebuild.

## By hand (no script)

1. Gitea web → Settings → Applications: create a token `qf-bg-<date>` with repository read/write and user read.
   Copy it once. (The web UI works with your security key; only the token API needs basic auth.)
2. Save the rule: `curl -H "Authorization: token <T>" https://gitea.home.arpa/api/v1/repos/bill/<repo>/branch_protections/main > rule.json`
3. Relax it: PATCH the same URL with `{"enable_status_check": false, "status_check_contexts": [], "protected_file_patterns": ""}`.
4. Merge: POST `/api/v1/repos/bill/<repo>/pulls/<N>/merge` with `{"Do": "merge", "head_commit_id": "<sha>"}`.
5. Restore: PATCH the rule with the saved `status_check_contexts`, `enable_status_check` and
   `protected_file_patterns` from rule.json, then GET it and compare.
6. Delete the token in Settings → Applications.

Undo of a wrong merge: revert it through a normal PR. Undo of a half-done run: restore the rule from the saved JSON
under `~/.local/state/quality-framework/break-glass/`. If you made a `qf-bg-*` token by hand, delete it in
Settings → Applications.

## Runbook

Entry points: `scripts/qf_bg/qfbg.py` (run only through `~/qfbg`), `scripts/qf_bg/qfbg-wrapper.sh` (the template),
`scripts/qf_bg/make_qfbg.py` (renders `~/qfbg`).

### Get inputs

- A browser signed in to Gitea, or able to sign in, with your security key at hand.
- The repo (`bill/<repo>`), the PR number and its head sha, from the session that opened the PR.
- William's Approve on that head in the Gitea web page. break_glass never relaxes required approvals.

### Install

The manager builds it from a clean detached worktree at the merged commit, as in "Build" above. Rebuild after any
change to `break_glass.py`, `qfbg.py`, `qfmc.py`, `oauth_login.py` or `config/qf-oauth-client.txt`, or the wrapper
refuses with `QFBG checkout mismatch`.

### Configure

qfbg has no settings of its own. The Gitea URL is qfmc's `URL` (`https://gitea.home.arpa`), and qfbg forces
`GITEA_URL` to it, so a stray value can't redirect the token. The OAuth app's client_id is pinned in
`config/qf-oauth-client.txt` (public app `qf-cli`, redirect `http://127.0.0.1/callback`). Two break_glass environment settings pass through the wrapper:
- `QF_BREAK_GLASS_LOCK_WAIT`: seconds to wait for its per-repo lock, default 600.
- `QF_SCOPED_REQUIRED`: `<owner>=<glob>` scoped-workflow checks that must have passed.

The qfbg lock and break_glass state live under `~/.local/state/quality-framework/`.

### Verify

- `=== DONE QFBG rc=0 (ok)` in `~/.local/state/quality-framework/william-run.log`.
- The PR shows merged.
- The output says `RESTORED OK`.

### Undo

- A wrong merge: revert it through a normal PR, which needs another qfbg run if it touches protected files.
- Protection left relaxed (break_glass exits 3, `RESTORE FAILED`): PATCH the rule back from the saved JSON it
  printed, under `~/.local/state/quality-framework/break-glass/`.
- End the access token before its hour is up: Settings → Applications → Authorized OAuth2 Applications → Revoke
  `qf-cli`.
- Remove the tool: `rm ~/qfbg`.
