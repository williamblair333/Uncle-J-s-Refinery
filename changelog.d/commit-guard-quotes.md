## 2027-01-01

### Fixed
- `scripts/commit_doc_guard.py` refused a good commit with "internal error (ValueError)" when the same command had
  quotes inside `"$(...)"`. It now reads each `$(...)` as a command of its own and checks the commit as usual. A command
  that it still can't read stays refused.
