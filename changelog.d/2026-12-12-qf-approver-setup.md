## 2026-12-12 — QF approval service: host setup script and unit (not run yet)

- `scripts/qf_approver/deploy/qf-approver.service`: system unit, `User=qf-approver`, socket folder
  `/run/qf-approver` (qf-approver:qf-approver-clients 0750, socket 0660), state `/var/lib/qf-approver` (0700),
  no network, code from root-owned `/usr/local/lib/qf-approver`, `SupplementaryGroups=qf-approver` so it can
  read the token folder `/etc/qf-approver` (root:qf-approver 0750) that bill can't.
- `scripts/qf_approver/deploy/qf-approver-setup.sh` (sudo, William runs it once): makes the user and group
  (bill is the only client), installs sha256-pinned copies of the unit and code, starts the service, and proves
  bill can't open the action log for writing, list the state folder, edit the code or read `/etc/qf-approver`,
  and that a test request round-trips. `--undo` copies the log out (sha256-checked) before it removes anything.
  Logged to `william-run.log` with `=== DONE QF-APPROVER-SETUP rc=` markers.
- `tests/test_qf_approver_setup.py`: pins match the files, unit and script agree, the installed layout runs.
