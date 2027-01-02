## 2027-01-02: the suite's temp folders

- `scripts/run_suite.py` gives each pytest process its own temp folder, `/tmp/pytest-rsPID-*/N` (test_agy_jail.py skips names with "pytest" in them). It goes when the part passed or the run was stopped. A failed part's folder stays until the next run_suite starts, and its output ends with the path.
- Sign of the old fault: `FileNotFoundError: /tmp/pytest-of-root/pytest-N` in the setup of many tests. Run such a CI job again. Plain pytest runs started side by side by hand still share `/tmp/pytest-of-USER`: give each its own `--basetemp=/tmp/pytest-NAME`.
