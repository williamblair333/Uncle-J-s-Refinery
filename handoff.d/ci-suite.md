## 2027-01-01

- The full-suite job had grown to 17-18 minutes of its 30. On 2027-01-01 several ran at once and three pull requests (#1090 to #1092) went red by the limit. Three processes now.
  To go back, put `.venv/bin/python -m pytest -q tests -rfs` into `.gitea/workflows/ci.yml` again. The GitHub copy of the
  workflow still runs one process.
- The script was reviewed by a second model; its cases (unloadable, hidden, linked and dangling files, no tests) are in tests/test_run_suite.py.
