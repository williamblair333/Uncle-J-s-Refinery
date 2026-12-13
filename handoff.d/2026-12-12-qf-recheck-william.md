## 2026-12-12 — QF 3.4b William's signed row (verify side)

- After merge: William generates his key (`ssh-keygen -t ed25519-sk`; the manager hands him the command). His
  public key goes into anatomy-lab `.quality/william.allowed_signers` with `namespaces="qf-recheck"`
  (break-glass). Then re-vendor recheck.py and re-copy qf-recheck.yml into anatomy-lab (break-glass).
  The line must be `william namespaces="qf-recheck" sk-ssh-ed25519@openssh.com <key>`. The judge refuses any
  plain key or `no-touch-required` line, so a wrong line shows up as ERROR `william-bad` on the first proof.
- Proof: his signed PASS on a figure → a row with checker `william`. A statement signed by another key → ERROR
  `william-bad`. An edit after signing → the model checks the figure. `just recheck-log` / `recheck-william`
  recipes come with the anatomy-lab re-vendor.
