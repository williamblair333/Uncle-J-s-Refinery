# qfx3: X3 + X5 in one run

After `bash ~/qfx3`, no agent session running as William's user `bill` can push or merge with his stored Gitea
credential, or use sudo without a password. One command applies both changes in order, checks them, and has an undo.

## Runbook

Entry points: `scripts/qf_x3/qfx3.py` (run only through `~/qfx3`), `scripts/qf_x3/qfx3-wrapper.sh` (the template),
`scripts/qf_x3/make_qfx3.py` (renders `~/qfx3`), `scripts/qf_x3/sudoers_edit.py` and `scripts/qf_x3/cred_step.py`
(steps 3 and 2, loaded from pinned bytes).

### Get inputs

Have these ready. The run asks for them in this order:

1. `y` or `n` for the host list. It prints `gitea.home.arpa` and `<IP>:3000`, with the IP from
   `getent hosts gitea.home.arpa`. Answer `n` if you push to Gitea under another name, then type each extra host
   (`name` or `name:port`) and end with an empty line.
2. A Gitea sign-in in your browser. The run prints a URL and asks your browser to open it; if no tab appears, open
   the URL yourself (it waits 5 minutes). Sign in with your security key and approve `qf-cli`. There is no Gitea
   password or TOTP prompt: since your keys were enrolled (12-19), Gitea refuses password logins for bill.
3. Your Unix password once, for `su`. This proves the password works before sudo depends on it.
4. Your sudo password, after the edit. sudo must now ask for it and accept it.

Before any of that, the run checks that it runs as `bill` on a terminal, that `qf-merge.timer` is active (from
`bash ~/qfmc probe-and-enable`), and that `~/qfbg` exists. After X3 the merge bot merges, and `~/qfbg` is how protected-path PRs merge.

### Install

The manager builds it from a clean worktree at the merge commit:

```bash
python3 scripts/qf_x3/make_qfx3.py > ~/qfx3.new
bash -n ~/qfx3.new
mv ~/qfx3.new ~/qfx3
```

The wrapper refuses to run if that checkout is dirty, moved off its commit, or any pinned file changed. Every run
writes `=== START QFX3` and `=== DONE QFX3 rc=N` lines to `~/.local/state/quality-framework/william-run.log`.

### Configure

qfx3 has no settings because every name it acts on is fixed in `qfx3.py` and pinned by the wrapper; the only
choice is the host list at the prompt. These are the fixed names:

- Repos that get agent-bot as a write collaborator: `bill/skillforge`, `bill/write_well`.
- The token `revoke` deletes: `automation`.
- State: `~/.local/state/quality-framework/qfx3/` (`journal.json` and the credential backup, both mode 0600).
- sudoers backups: `/var/backups/qfx3/<UTC stamp>/`, root only.

`bash ~/qfx3` (the same as `bash ~/qfx3 apply`) then:

1. Makes agent-bot a write collaborator on both repos. A grant that is already write or higher is left alone.
2. Backs up and removes the stored Gitea credential for each host, through `git credential`.
3. Turns bill's sudoers `NOPASSWD:` lines into `PASSWD:`. One root helper backs up each file, checks the edit with
   `visudo`, and installs it. If sudo then refuses your password, or you press Ctrl-C, or the terminal closes before
   it finishes, the helper puts every file back.
4. Runs `check`.

apply can be resumed. The journal records each finished step, and a rerun starts at the first unfinished one. If step
3 refuses (a locked or wrong password, a `NOPASSWD` line for another user, a continued line, an include outside
`/etc/sudoers.d`), steps 1 and 2 stay done. Fix what it names and run `bash ~/qfx3` again, or run `bash ~/qfx3 undo`.

Gitea access uses your own login: the browser sign-in gives the run an access token that expires in 1 hour and is
kept in memory only (OAuth2 with PKCE, `scripts/qf_merge/oauth_login.py`). No token is minted, so nothing is left
behind. A run that takes longer than the hour fails with `Gitea HTTP 401`; run it again and it resumes. To end the
token early: Gitea > Settings > Applications > Authorized OAuth2 Applications > Revoke `qf-cli`.

### Verify

```bash
bash ~/qfx3 check
```

It prints `ok` or `FAIL` for each item, then `CHECK PASSED` or `CHECK FAILED`:

- no stored credential for each host;
- sudo asks for a password (`sudo -n true` fails and `sudo -n -l` shows no `NOPASSWD`);
- agent-bot has write on both repos;
- approval-watch stops with rc 10 (retired at X3);
- an info line saying whether revoke has run, and whether it proved the delete. (The browser sign-in can't list
  your tokens: Gitea's token list needs a password login.)

Every check is recorded in the journal with its time. Run it again after a sudo upgrade: a new package can bring
`NOPASSWD` back.

The nightly drift audit (`scripts/qf-drift-audit.sh`, cron 05:30) also checks this once apply has run (q130): it runs
`/usr/bin/sudo -n true` as bill and alerts if it succeeds. It also alerts if sudo fails without saying a password is
required, since that proves nothing. It is silent before apply and after an undo. A machine that is off at 05:30
skips a night. Each night leaves one "a password is required" line in the auth log; that is this check, not an
attack. By hand: `sudo -n true; echo $?` must print 1 after `sudo: a password is required`.

#### Revoke, 12 hours later

```bash
bash ~/qfx3 check
bash ~/qfx3 revoke
```

revoke is refused unless apply finished, checks have passed with no failure for at least 12 hours, and the last check
is under an hour old. You delete the token yourself; the run proves it:

1. It tests the stored credential that apply backed up: `GET /user` with it must work, and it prints the login (it
   must be `bill`). If it already answers 401, it can't prove anything, so revoke stops and keeps the backup.
2. It prints the step: open `https://gitea.home.arpa/user/settings/applications`, find `automation` under Access
   Tokens, click Delete, confirm. There is no CLI way while your security keys are enrolled: Gitea's token API needs
   a password login, which WebAuthn turns off.
3. You type `DONE` (or `NO` to stop; nothing changes).
4. It tests the stored credential again: it must answer 401 now. If it still works, revoke fails and keeps the backup.

**Deleting the token can't be undone.** Only after the 401 does it delete the credential backup in
`~/.local/state/quality-framework/qfx3/` and check it is gone. Until revoke, that backup holds the stored credential
in plain text (mode 0600), and any process running as bill can read it, agent sessions included. Run revoke as soon
as the 12 hours are up.

To mint a replacement by hand, if something you rely on turns out to need it:

- Browser: `https://gitea.home.arpa/user/settings/applications` > Generate New Token, name `automation`, pick the
  scopes it needs.
- CLI: none while your security keys are enrolled (same reason as above).

### Undo

```bash
bash ~/qfx3 undo
```

It reverses the steps in the order 3, 2, 1:

- puts the sudoers backups back (sudo asks for your password);
- restores the stored credential from the backup;
- removes agent-bot where this run added it, or sets back the permission it had.

After revoke, the restored credential is a dead token.

#### By hand, if sudo itself is broken

1. Boot to a root shell (recovery mode).
2. List the backups: `ls /var/backups/qfx3/`. Pick the newest stamp.
3. Each file name uses `__` for `/`. For example, `etc__sudoers.d__90-bill` goes back to `/etc/sudoers.d/90-bill`.
   Copy each one back:

```bash
cp /var/backups/qfx3/<stamp>/etc__sudoers.d__90-bill /etc/sudoers.d/90-bill
```

4. Run `visudo -c`. It must say every file parsed OK.

The credential by hand: `git credential approve < backup-entry` works for each entry in the backup JSON. Each entry
needs `protocol=`, `host=`, `username=`, `password=` lines and an empty line at the end. Browser: Gitea >
`bill/<repo>` > Settings > Collaborators to remove agent-bot.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | ok |
| 1 | not run as bill, or another qfx3 is running |
| 2 | bad argument |
| 3 | refused; this run changed nothing more |
| 4 | failed (the message says what to do) |
| 5 | check failed |
