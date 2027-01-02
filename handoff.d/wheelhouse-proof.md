## 2027-01-02: offline copies need a proof

- `verify_one` in `scripts/wheelhouse.sh` writes `verified-at`; `check_wheelhouse` in `healthcheck.sh` reads its age. A new build starts without it, so a proof belongs to one copy.
- Found by a review of the merged change that brought the copies in. No copy on the main PC was bad: both passed on 2026-12-27.
