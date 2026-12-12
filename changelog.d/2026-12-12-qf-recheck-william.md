## 2026-12-12 — QF 3.4b: William's signed re-check row

- `recheck.py`: a drawn figure with a signed statement from William under `.quality/recheck-william/` gets his
  PASS or FAIL as the row (checker `william`), with no model call. The statement binds repo, PR, figure and the
  figure's git tree. The signature is verified with `ssh-keygen -Y verify` against BASE's
  `.quality/william.allowed_signers`. A stale statement goes back to the model. Anything else wrong is ERROR
  `william-bad`. New `william-sign` subcommand for his side (refuses a dirty figure).
- `deploy/qf-recheck.yml`: stages the BASE key, HEAD's statements and `git ls-tree HEAD figures/` as data, and
  passes them to `check`. Deploy tests pin the key to BASE.
- `allowed_signers_ok`: before any verify, every key line must be principal `william`, a security-key type
  (`sk-ssh-ed25519` / `sk-ecdsa`, key blob agreeing), and options limited to `namespaces="qf-recheck"` and
  `verify-required`. A plain key or `no-touch-required` never verifies (the manager's review, enforcing William's
  FIDO decision in code).
- 55 new tests. The end-to-end ones sign with a throwaway plain ed25519 key and stand in the key rule. The rule's
  own tests use synthetic sk public-key lines, and one end-to-end test shows the real rule refusing a plain-key
  signature. His real key is a FIDO ed25519-sk key (William's decision, 12-12), which he generates himself.
