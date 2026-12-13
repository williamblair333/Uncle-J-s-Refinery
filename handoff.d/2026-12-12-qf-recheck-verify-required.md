## 2026-12-12 — QF f25 part 1: verify-required mandatory for William's keys

- `allowed_signers_ok` refuses a `william` line without `verify-required` (manager decision on the f18 options).
  Checked against the old rule: no-options, namespace-only and mixed two-line files were accepted before and are
  refused now; a two-key file and keys with application `ssh:qf-recheck` (William's guide,
  review/quality-framework/FIDO-KEY-SETUP.md) are accepted by both.
- `test_spare_key_verifies_and_removing_a_line_revokes_it`: real `ssh-keygen`, two fixture keys, removal makes
  that key's signature fail. Same check by hand on 12-12: rc 0 before, 255 after.
- The job image `local/mx-runner:25` (fd12c504a194) has `/usr/bin/ssh-keygen`, OpenSSH 10.0p2 (checked 12-12).
- Next (f25): re-vendor recheck.py + qf-recheck.yml into anatomy-lab with the `recheck-william` (key-file argument)
  and `recheck-log` recipes. Break-glass for both repos.
