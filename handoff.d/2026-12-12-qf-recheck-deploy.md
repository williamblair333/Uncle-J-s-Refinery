## 2026-12-12 — QF 3.4 re-check deploy (B3)

- After merge (B4): copy `qf-recheck.yml` verbatim to anatomy-lab `.gitea/workflows/` (break-glass), vendor
  `recheck.py` + prompt + `review.py` under `.quality/`, and add `.quality/recheck.toml`. Then start the runner with
  `review-runner.sh up anatomy`, check it with `status anatomy` then `status` (voice still online), and probe that
  bill can't read or append the ledger.
- The required status goes on only after a real FAIL batch, then a real PASS batch. The B1b build-isolation fix
  (figure workflow) is a blocker before any proof counts.
