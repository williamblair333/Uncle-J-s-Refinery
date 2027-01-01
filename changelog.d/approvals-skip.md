## 2027-01-01

- `just approvals --touch --skip 2 --skip 3` leaves out both. Only the last `--skip` counted before, so the touch
  would have approved number 2. `--skip 2,3` was right all along.
