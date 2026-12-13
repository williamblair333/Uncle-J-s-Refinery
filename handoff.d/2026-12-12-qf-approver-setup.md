## 2026-12-12 — QF 3.5: qf-approver setup script (code; William's sudo run comes after merge)

- Manager decision (12-12 13:4x): a separate `qf-approver` system user owns the state folder and actions.log,
  not an anchored head hash, because a head hash still needs a store the session uid can't write.
- The setup script pins sha256 of the unit, service.py, log.py and cli.py. Any later change to those files
  needs a re-pin in the same PR (the test fails otherwise) and a re-install: `--undo` then setup. The log is
  copied to `~/qf-drop/stage3` on undo.
- The unit has `PrivateNetwork=yes`. The Telegram approval bot (next) needs network, so that PR loosens it
  (allow outbound to the Telegram API only) and re-pins.
- Not run on any host: no root here. Checked: 4 new tests + 44 existing pass; pin test red with one pin
  character flipped; shellcheck clean; `systemd-analyze verify` has no finding for this unit.
- Manager review r1 (14:17), both fixed with tests red on 08b0ed1: the unit runs with Group=qf-approver-clients,
  and initgroups adds only groups that list the user as a member, so `SupplementaryGroups=qf-approver` is needed
  for the token folder (proof checks the live process's Groups); the stage folder is removed by the single EXIT
  trap, because an explicit `exit 1` never fired the old ERR trap.
- Open shells pick up the qf-approver-clients group only after a new login.
