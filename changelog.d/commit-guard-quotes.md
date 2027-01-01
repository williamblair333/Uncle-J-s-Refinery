## 2027-01-01

### Fixed
- `scripts/commit_doc_guard.py` refused a good commit with "internal error (ValueError)" when the same command had
  quotes inside `"$(...)"`. It now reads such a command with the quotes blanked and checks the commit as usual.
