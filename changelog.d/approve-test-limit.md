## 2027-01-01

### Fixed
- `tests/test_approve.py` gave the stand-in key 3 seconds. That is very likely why, with CI overloaded on
  2027-01-01, the same test failed on two pull requests that had nothing to do with it. It is 20 seconds now, and a failure shows what
  `just approve` really printed; before, pytest ran it again to word the failure and showed that second, good run.
