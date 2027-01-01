## 2027-01-01

### Added
- `scripts/tool_claims.py` also checks sentences about this repo's own scripts (`package = "repo"` in
  `bench/tool-claims.toml`). 14 sentences in CLAUDE.md, such as refusal codes, log files and off switches, are tied to the
  code that makes them true.

### Fixed
- `scripts/qf_finish_check.py`: a results file with a `MEASURED` line in another form, such as `7/8`, no longer counts as
  proof. The line was skipped, so one good line next to it was enough.
