## 2026-12-12 — QF 3.4b William's signed row (verify side)

- After merge: William generates his key (`ssh-keygen -t ed25519-sk`; the manager hands him the command). His
  public key goes into anatomy-lab `.quality/william.allowed_signers` with `namespaces="qf-recheck"`
  (break-glass). Then re-vendor recheck.py and re-copy qf-recheck.yml into anatomy-lab (break-glass).
- Proof: his signed PASS on a figure → a row with checker `william`. A statement signed by another key → ERROR
  `william-bad`. An edit after signing → the model checks the figure. `just recheck-log` / `recheck-william`
  recipes come with the anatomy-lab re-vendor.
