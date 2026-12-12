## 2026-12-12 — QF action wrappers: qf-send, qf-spend (3.5)

- `scripts/qf_approver/send.py`: sends only `approved/FIGURE/SHA12/`, hashes a staged copy (must match SHA12),
  asks the approval service once (16-minute wait), and only on `approved` renames the copy into
  `~/qf-handoff/DEST/FIGURE/SHA12/` read-only. Otherwise nothing is left.
- `scripts/qf_approver/spend.py`: records the decision on a spend; pays nothing.
- `scripts/qf_approver/client.py`: one request per call, no retry.
- `~/qf-handoff` added to the invention-guard and action-guard roots (manager 12-12).
