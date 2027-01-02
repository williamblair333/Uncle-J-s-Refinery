## 2027-01-01

### Changed
- CI runs the full test suite in three processes (`scripts/run_suite.py`): 7.5 minutes instead of 17 to 18 on the main PC,
  with the same 10,780 tests. Each merge runs it twice. pytest itself names the files, so none is left out, and one that
  dies or can't load fails the job.
