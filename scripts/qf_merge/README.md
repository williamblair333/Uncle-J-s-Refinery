# QF merger

Use a reviewed, stable checkout as bill — use a dedicated detached worktree at
the merged commit. The wrapper pins the checkout HEAD, cleanliness, and all six
file hashes (`qfmc.py`, `qf_merge.py`, both systemd units, and both config
files), and refuses to run unless all of them match.

The default Gitea URL is https://gitea.home.arpa. That name points at the Pi
proxy, so credentials and tokens leave this host over TLS, checked against the
system CA store (the autark root CA). The Pi ends the TLS session. The hop from
the Pi on to Gitea is plain HTTP on the LAN unless the Gitea setup says
otherwise, so this is not end-to-end TLS. Do not run apply from an untrusted
checkout.

From the repository root, build the wrapper:

```bash
umask 077
python3 scripts/qf_merge/make_qfmc.py > ~/qfmc.new && chmod 700 ~/qfmc.new && mv ~/qfmc.new ~/qfmc
~/qfmc check
~/qfmc apply          # installs everything, leaves the timer off: "probe not run"
~/qfmc probe          # protected-file probe with the installed token; a pass writes probe.json
~/qfmc enable-timer   # starts the timer only if probe.json matches the installed token and qf_merge.py
~/qfmc probe-and-enable   # probe, then enable-timer, in ONE browser sign-in
~/qfmc check
```

After an install, the one command William runs is `bash ~/qfmc probe-and-enable`. A failed probe or enable
lists only what that run changed. When nothing is left it says the install is intact; fix the cause and run it
again, with no re-apply and no rollback.

Since 12-19 apply no longer probes or starts the timer. On 12-18 four live
probes inside apply failed with "405 Not all required status checks
successful", which a 28.4.0 container never reproduced. Each step now stands
alone. `/var/lib/ci-qfgate/merge/probe.json` (root, 0600) holds the token id,
the sha256 of the installed `qf_merge.py` and the pass time, never the token.
Apply and every probe run delete it first, so a re-apply (new token) or a
failed probe always needs a new pass, and rollback deletes it before anything
else. Apply writes `token-id.json` right after `/token`, and probe refuses
unless it equals the inventory's latest_token id. `enable-timer` needs no Gitea
login. It turns the timer back off if the token or timer check fails afterwards.
The pass covers the token id and `qf_merge.py` only. A hand edit to the units or
the token file after the probe is not caught, so re-run probe after one.

Run
`bash ~/qfmc rollback` to stop the service, remove units, revoke tokens,
remove access and archive the entire state directory. Rollback uses
inventory.json even if the repo list changes. The account and approval
settings remain. Apply records completed changes in the inventory and
removes collaborator and merge whitelist access for dropped repositories.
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
   root:root 0644. (The script pipes the bytes the wrapper verified to
   `sudo install ... /dev/stdin <dest>` and never reads those files again, q132;
   by hand, `sudo install -o root -g root -m 0644 <file> <dest>` from a clean checkout.)
   Undo after stopping by removing just those two units,
   reloading systemd and revoking tokens. Rename the entire state directory
   with `sudo mv -T /var/lib/ci-qfgate/merge /var/lib/ci-qfgate/merge-removed-$(date -u +%Y%m%d%H%M%S%6N)`.
   Keep all files including merge.log inside the archive.
   Verify GET /api/v1/user with the installed token
   returns qf-merger before revoking older qf-merge- tokens.
5. In each listed repository's collaborator settings grant qf-merger
   Write. Bare names belong to bill. Remove that grant to undo.
6. Save each main protection rule. Enable the merge whitelist, keep existing users and add bill
   and qf-merger. Unless main's .quality/tier says tool or sketch, require
   at least one approval and enable the approval whitelist with bill alone.
   Use the repo's default branch, whatever it's called. If that isn't main, skip the repo when the branch has
   no rule of its own name or the rule has no protected_file_patterns. Take
   qf-merger off any branch it worked on before. When every repo is verified, write each repo and branch to
   branches.json (root, 0644): qf_merge.py merges into no other default branch. Apply empties the file before its
   first change, so nothing merges until an apply has finished.
   Read back each changed rule and verify both whitelist settings as
   applicable before proceeding. Restore saved fields to undo.
7. On qf-canary/qf-restore-canary grant and verify Write access for
   qf-merger. Add it to the existing main merge whitelist and verify
   membership. Preserve the other users and protected file patterns.
   Remove the grant and added membership on rollback.

   The probe runs in its own repo, `bill/qfmc-probe`, not the canary. Since
   12-19: the canary probes (PRs 25, 26) got 405 "Not all required status
   checks successful" although their branch rule had status checks off.
   Gitea 28.4.0 also applies the REQUIRED SCOPED WORKFLOWS of the repo's owner
   and of the instance to every PR, whatever the branch rule says
   (services/pull/commit_status.go IsPullCommitStatusPass →
   EffectiveRequiredContexts). qf-canary's owner has them (the QF gate floor),
   and the merge came 0.3 s after the PR opened, before any status. Owner bill
   has none (bill-owned PRs carry only their own CI contexts and merge). If a
   probe ever answers "required status checks" again, a required scoped
   workflow now covers owner bill or the instance: the probe stays
   inconclusive and says so. tests/test_qfmc_real_gitea.py reproduces both
   cases on the real image by seeding `action_scoped_workflow_source`.

   As bill, make sure `bill/qfmc-probe` exists: private, Actions off
   (`has_actions` false), created through `POST /admin/users/bill/repos`
   (the admin route; it works with the sign-in's OAuth token). Its `main` rule has
   `protected_file_patterns` equal to qf-canary main's, `enable_merge_whitelist`
   true, `merge_whitelist_usernames` [bill], `enable_status_check` false and
   `required_approvals` 0; read it back. `check` fails when the copy drifts,
   or when qf-merger still has access. `probe` creates or repairs the repo
   itself, so an existing install needs no re-apply. What this proves: Gitea
   enforces the COPIED patterns against qf-merger.

   For the probe only, add qf-merger as a write collaborator, then add it to
   the whitelist ([bill, qf-merger]; Gitea silently drops a whitelisted user
   without write access). Afterwards, also on failure, remove the collaborator
   and read back that it is gone and out of the whitelist. Rollback deletes
   the repo.

   Browser: Gitea > bill/qfmc-probe > Settings > Collaborators (add or remove
   qf-merger) and > Branches (the rule). CLI (a password login is refused while
   your security keys are enrolled, so use a token you made in Settings > Applications):
   `curl -H 'Authorization: token <T>' -X DELETE https://gitea.home.arpa/api/v1/repos/bill/qfmc-probe/collaborators/qf-merger`.

   As bill, create a fresh qfmc-probe-<unique stamp> branch from main of
   bill/qfmc-probe for each probe. Add .quality/qfmc-probe first, then on the
   second branch add .gitea/workflows/qfmc-probe.yml. Open a PR to main.
   With the qf-merger token POST to
   /api/v1/repos/bill/qfmc-probe/pulls/<n>/merge with Do=merge,
   head_commit_id equal to the PR head SHA and delete_branch_after_merge
   false. If Gitea answers 405 "Please try again later" (mergeability not
   computed yet), wait 2 s and retry, at most 10 times. Read back the PR after
   each attempt.

   * Any 2xx or a PR marked merged means stop. Keep the timer off and
     revert any merge through a reviewed PR.
   * Only HTTP 405 with a message containing `protected file` (ignoring
     case; Gitea 28.4.0's protected-file refusal) and an unmerged PR passes.
   * Every other result is inconclusive, "Not all required status checks
     successful" included. Keep the timer off.

   Close each unmerged PR and delete its branch even on failure. Proceed
   to the next probe only after a pass and successful cleanup. This is
   `bash ~/qfmc probe`, a separate run after apply. It uses the token
   installed in /var/lib/ci-qfgate/merge/token and keeps it on failure,
   with the timer off. Before probing it deletes probe.json. After both
   passes it writes probe.json with the inventory's latest_token id, the
   sha256 of the installed qf_merge.py and the time. By hand:
   `sudo rm -f /var/lib/ci-qfgate/merge/probe.json` first, then
   `printf '{"token_id": N, "qf_merge_sha256": "S", "passed_at": "T"}' | sudo install -o root -g root -m 0600 /dev/stdin /var/lib/ci-qfgate/merge/probe.json`
   with N from `sudo cat /var/lib/ci-qfgate/merge/inventory.json` (latest_token.id) and S from
   `sudo sha256sum /var/lib/ci-qfgate/merge/qf_merge.py`. Undo: delete probe.json.
8. `bash ~/qfmc enable-timer` (no Gitea login) checks that probe.json
   names the inventory's latest_token id and the installed qf_merge.py
   sha256, and that no probe is unfinished. Only then does it run
   `sudo systemctl daemon-reload` and
   `sudo systemctl enable --now qf-merge.timer`. Verify the timer is
   active, check token ownership and mode with stat and inspect the last
   five merge.log lines. Undo first with
   `sudo systemctl disable --now qf-merge.timer` and
   `sudo systemctl stop qf-merge.service`.

## Runbook

Entry points: `scripts/qf_merge/qf_merge.py` (scheduled by `scripts/qf_merge/deploy/qf-merge.timer`, which runs
`/usr/bin/python3 -I -S /var/lib/ci-qfgate/merge/qf_merge.py` every 2 minutes as `ci-qfgate`),
`scripts/qf_merge/qfmc.py` and `scripts/qf_merge/qfmc-wrapper.sh` (William's one-time bootstrap, `bash ~/qfmc`), built by
`scripts/qf_merge/make_qfmc.py` (`python3 scripts/qf_merge/make_qfmc.py > ~/qfmc.new && chmod 700 ~/qfmc.new && mv ~/qfmc.new ~/qfmc` from a clean detached worktree).

### Get inputs

- Read access to the Gitea as bill (admin): a browser sign-in with your security key, approving the public app
  `qf-cli` (client_id pinned in `config/qf-oauth-client.txt`). The run prints the URL and waits 5 minutes. The access
  token expires in 1 hour and is never written anywhere; to end it early, Gitea > Settings > Applications >
  Authorized OAuth2 Applications > Revoke `qf-cli`.
- sudo on this host. The `ci-qfgate` user and `/var/lib/ci-qfgate` must already exist. On a fresh host `apply` fails without them, so create the account and its home first (the gate-runner setup does both). dma64 already has them.
- The governed repo list (`config/qf-drift-repos.txt`) and the gate contexts (`config/qf-gate-contexts.txt`).

### Install

Build the wrapper with `scripts/qf_merge/make_qfmc.py` as described above, then run `bash ~/qfmc`. The wrapper refuses
to run (`QFMC checkout mismatch: ...`) unless the checkout HEAD, its cleanliness and all six installed files still match
the build. It creates `qf-merger` and its token, and installs
`qf_merge.py` with the lists under `/var/lib/ci-qfgate/merge`. It installs the units, sets collaborators and
protection, and stops with `qf-merge.timer` off ("probe not run"). Then `bash ~/qfmc probe` runs the protected-file
probe and records a pass, and `bash ~/qfmc enable-timer` starts the timer only for a matching pass. Each run's log gets
`=== START QFMC` and `=== DONE QFMC rc=N` lines.

### Configure

- Kill switch: create `/var/lib/ci-qfgate/merge/STOP`; the next run exits before it reads the token.
- `MAX_MERGES_PER_RUN` is 3. The cooldown for a refused, unchanged head is 24 h.
- The bot works on each repo's default branch, whatever it's called, and only if `branches.json` names it. qfmc writes
  that file after it has set up and read back the branch's rule. A repo not in the file is skipped, even on
  `main`. Only when there is no file at all, because qfmc has never written one, does every repo count as `main`. An
  unfinished apply leaves the list empty, so nothing merges. If a default branch is renamed or changed, the bot skips
  the repo until the next `bash ~/qfmc`.
- Tier comes from that branch's `.quality/tier`. A missing or unknown tier counts as critical and needs bill's approval on
  the head sha.
- In a critical repo, an approval signed with William's security key counts like his web approval, if `regent.py` and
  `regent.allowed_signers` are installed. The signature is posted as a review comment by anyone, and counts for one PR
  at one head commit for at most a day. The bot first sends William a Telegram message naming the PR, then waits two
  minutes. Requesting changes cancels it. If the message can't be sent, nothing merges. To turn this off, create
  `/var/lib/ci-qfgate/merge/regent.off`; the web approval keeps working.
- Required contexts come from that branch's protection (`status_check_contexts` when `enable_status_check`
  is true) plus any per-repo extras in `config/qf-gate-contexts.txt`. A repo whose default branch isn't protected
  is skipped. With an empty combined set, a PR merges only when every status on its head is green, or when the head has
  no status at all and the PR has been quiet for 15 minutes.
- A PR that is open, not held and not a draft, and has been mergeable and green for 3 days without merging, gets one line
  a day in `merge.log`: `stuck: mergeable and green for 3 days, skip <reason>`. Log only. The clock is kept in
  `stuck.json`; it restarts on a new head, or after an hour in which the bot didn't see the PR mergeable and green.
- To add or remove a governed repo, commit and merge the list change, check out a fresh clean detached worktree at the new commit, rebuild `~/qfmc` with `make_qfmc.py`, and then run `bash ~/qfmc`.

### Verify

`bash ~/qfmc check` reads back the account (not admin), the token file's owner and mode, the collaborators, the
merge allowlist and approvals for each repo, and the timer state. It also prints the last 5 lines of
`/var/lib/ci-qfgate/merge/merge.log`. `journalctl -u qf-merge.service -n 20` shows the latest runs.

### Undo

`bash ~/qfmc rollback`. It stops and removes the timer and units, revokes qf-merger's tokens, and removes qf-merger
from the collaborators and merge allowlists. The repos come from the install inventory. It moves
`/var/lib/ci-qfgate/merge` to `/var/lib/ci-qfgate/merge-removed-<UTC stamp>`, keeping `merge.log`
and all other files inside the archive. It exits non-zero and lists anything
left over. The qf-merger account itself stays: delete it by hand in Site Administration if wanted.
