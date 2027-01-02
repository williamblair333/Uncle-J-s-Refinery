## 2027-01-02: wheelhouse keeps the last proven copy

- `wheelhouse.sh build` keeps `<venv>.old` when it has `verified-at` and the newer copy hasn't; the newer, unproven one is replaced. To go back to the older copy: `bash scripts/wheelhouse.sh restore .venv.old DEST`.
