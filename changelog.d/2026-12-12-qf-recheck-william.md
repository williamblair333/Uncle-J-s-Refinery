## 2026-12-12 — QF 3.4b: William's signed re-check row

- `recheck.py`: a drawn figure with a signed statement from William under `.quality/recheck-william/` gets his
  PASS or FAIL as the row (checker `william`), with no model call. The statement binds repo, PR, figure and the
  figure's git tree. The signature is verified with `ssh-keygen -Y verify` against BASE's
  `.quality/william.allowed_signers`. A stale statement goes back to the model. Anything else wrong is ERROR
  `william-bad`. New `william-sign` subcommand for his side (refuses a dirty figure).
- `deploy/qf-recheck.yml`: stages the BASE key, HEAD's statements and `git ls-tree HEAD figures/` as data, and
  passes them to `check`. Deploy tests pin the key to BASE.
- 33 new tests use a throwaway ed25519 key as a fixture. His real key is a FIDO ed25519-sk key (William's
  decision, 12-12), which he generates himself.
