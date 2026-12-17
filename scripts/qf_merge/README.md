# QF merger

Use a reviewed, stable checkout as bill. The wrapper pins only qfmc.py.
Review the installer inputs (merger, both config files and both units) too.
The default Gitea URL follows the drift audit at http://10.0.0.100:3000.
This sends Basic credentials and tokens over plaintext HTTP. Verify the
transport is trusted before use, or set both scripts to the trusted HTTPS
endpoint before pinning. Do not run apply from an untrusted checkout.

From the repository root, build the wrapper after verifying the digest.

```bash
script="$PWD/scripts/qf_merge/qfmc.py"
digest=$(sha256sum "$script" | cut -d' ' -f1)
umask 077
sed -e "s|@SCRIPT@|$script|g" -e "s|@SHA256@|$digest|g" \
  scripts/qf_merge/qfmc-wrapper.sh > ~/qfmc
chmod 700 ~/qfmc
~/qfmc check
~/qfmc apply
~/qfmc check
```

Use a simple checkout path without shell or sed metacharacters. Run
`~/qfmc rollback` to disable, revoke, remove access and archive state.
Use the same repo list for rollback. It leaves the account and approval
requirements in place. Reapplying rotates the password and mints a new
token. Revoke superseded tokens in Gitea. For a temporary pause create
`/var/lib/ci-qfgate/merge/STOP` with sudo and remove it to resume.

## Manual steps and undo

1. Sign in as bill and verify GET /api/v1/user returns bill with is_admin
   true. Sign out afterwards. Stop qf-merge.timer and qf-merge.service
   before changing a running installation.
2. In Site Administration create private non-admin qf-merger with email
   qf-merger@localhost.invalid, a random 32-byte password and no forced
   password change. Verify an existing account is non-admin. To undo,
   disable the newly created account after removing its access.
3. Reset an existing account to a fresh random password. As qf-merger
   create qf-merge-<UTC timestamp> under Settings → Applications with
   write:repository only. Revoke its tokens there on rollback and reset
   the password again. Never put credentials in shell arguments or logs.
4. Use sudo install -d with owner and group ci-qfgate and mode 0700 for
   /var/lib/ci-qfgate/merge. Pipe the token from a hidden prompt to
   `sudo install -o ci-qfgate -g ci-qfgate -m 0600 /dev/stdin /var/lib/ci-qfgate/merge/token`.
   Install qf_merge.py, config/qf-drift-repos.txt and config/qf-gate-contexts.txt
   there and deploy/qf-merge.{service,timer} in /etc/systemd/system, all
   root:root 0644. Undo after stopping by removing just those two units,
   reloading systemd and moving the whole state directory to
   merge-removed-<stamp> alongside it. Preserve merge.log.
5. In each listed repository's collaborator settings grant qf-merger
   Write. Bare names belong to bill. Remove that grant to undo.
6. Save each main protection rule. Keep existing merge users and add bill
   and qf-merger. Unless main's .quality/tier says tool or sketch, require
   at least one approval and enable the approval whitelist with bill alone.
   Restore saved fields to undo. No main rule on a non-main repo is skipped.
7. On qf-canary/qf-restore-canary create two separate branches from main
   as bill, each named qfmc-probe-<unique stamp>. Add .quality/qfmc-probe
   on one and .gitea/workflows/qfmc-probe.yml on the other. Open each PR
   and POST /api/v1/repos/qf-canary/qf-restore-canary/pulls/<n>/merge as
   qf-merger with Do=merge and head_commit_id set to that PR's SHA. Set
   no statuses. Expect non-2xx each time. Close PRs and delete branches.
   If merged, keep the timer off and revert through a reviewed PR.
   The canary is outside the supplied drift list. Verify access separately.
   A refusal can also mean missing permissions or gates.
8. Run `sudo systemctl daemon-reload` and
   `sudo systemctl enable --now qf-merge.timer`. Verify the timer is
   active, check token ownership and mode with stat and inspect the last
   five merge.log lines. Undo first with
   `sudo systemctl disable --now qf-merge.timer` and
   `sudo systemctl stop qf-merge.service`.
