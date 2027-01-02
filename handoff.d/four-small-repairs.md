## 2027-01-02: four small repairs

- From a second look at #1113, #1114, #1117, #1120, #1121 and #1124 by another model; its three claims were real, one of them known.
- `features/product-quality/hooks/pr-gate-guard.sh`: `cd`, `pushd` and `popd` count only at the start of a command. `command cd` isn't seen.
- `scripts/wheelhouse.sh`: a failed `verify` removes `verified-at`; the copy stays.
- `install.sh`: the PyPI answer goes to a file. A test refuses `again ... |`.
- Known and left: `git clone --depth 1 >log URL` still passes the alternatives gate.
