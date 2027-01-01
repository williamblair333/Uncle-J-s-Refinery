## 2027-01-01

### Added
- `scripts/ask_gate.py`: a reply that says nothing is due is sent back once when the repo's `state/open-work.json`
  has no current entry (at most 3 days old, with a reason) for an open item of `STANDARDS.md`. A repo without that
  file isn't affected. Why: the manager session logged "quiet" some 40 times in four days and repeated an old "nothing is due" note
  while 10 of 23 standards were open.
