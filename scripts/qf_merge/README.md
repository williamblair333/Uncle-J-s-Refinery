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
`~/qfmc rollback` to disable, revoke, remove access and remove installed
files. Rollback uses inventory.json even if the repo list changes. It keeps
merge.log, the inventory, token metadata, the account and approval settings.
Reapplying rotates the password and revokes older qf-merge- tokens after
verifying the new token. For a temporary pause create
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
   reloading systemd and removing the installed token, code and config.
   Preserve merge.log. Verify GET /api/v1/user with the installed token
   returns qf-merger before revoking older qf-merge- tokens.
5. In each listed repository's collaborator settings grant qf-merger
   Write. Bare names belong to bill. Remove that grant to undo.
6. Save each main protection rule. Enable the merge whitelist, keep existing users and add bill
   and qf-merger. Unless main's .quality/tier says tool or sketch, require
   at least one approval and enable the approval whitelist with bill alone.
   Skip protection changes when the default branch differs from main.
   Read back each changed rule and verify both whitelist settings as
   applicable before proceeding. Restore saved fields to undo.
7. On qf-canary/qf-restore-canary grant and verify Write access for
   qf-merger. Add it to the existing main merge whitelist and verify
   membership. Preserve the other users and protected file patterns.
   Remove the grant and added membership on rollback.

   As bill, create a fresh qfmc-probe-<unique stamp> branch from main
   for each probe. Add .quality/qfmc-probe first, then on the second
   branch add .gitea/workflows/qfmc-probe.yml. Open a PR to main.
   Set no statuses. With the qf-merger token POST to
   /api/v1/repos/qf-canary/qf-restore-canary/pulls/<n>/merge with Do=merge,
   head_commit_id equal to the PR head SHA and delete_branch_after_merge
   false. Read back the PR after each attempt.

   * Any 2xx or a PR marked merged means stop. Keep the timer off and
     revert any merge through a reviewed PR.
   * Only HTTP 405 or 409 with a message containing `protect` (ignoring
     case) and an unmerged PR passes.
   * Every other result is inconclusive. Keep the timer off.

   Close each unmerged PR and delete its branch even on failure. Proceed
   to the next probe or timer only after a pass and successful cleanup.
   On failure revoke the newly minted token.
8. Run `sudo systemctl daemon-reload` and
   `sudo systemctl enable --now qf-merge.timer`. Verify the timer is
   active, check token ownership and mode with stat and inspect the last
   five merge.log lines. Undo first with
   `sudo systemctl disable --now qf-merge.timer` and
   `sudo systemctl stop qf-merge.service`.
