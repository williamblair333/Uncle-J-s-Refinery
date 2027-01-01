## 2027-01-01

### Added
- `scripts/tool_claims.py` also checks sentences about this repo's own scripts (`package = "repo"` in
  `bench/tool-claims.toml`). 14 sentences in CLAUDE.md, such as refusal codes, log files and off switches, are tied to the
  code that makes them true. So are 38 sentences in README.md: schedules, limits, ports, off switches, last output lines.
- A test fails when a skill that the model can start by itself has no recorded run with and without it
  (`tests/test_skill_red_green.py`). All 39 have one.

### Fixed
- `scripts/qf_finish_check.py`: a results file with a `MEASURED` line in another form, such as `7/8`, no longer counts as
  proof. The line was skipped, so one good line next to it was enough.
- The docs said that Langfuse and the weekly session report count tokens and flag sessions over 40k. Neither does: the
  Langfuse hook sends no usage. README.md, docs/STACK.md, the report's README and the `/stats` command say so now.
- README.md said agy gets the same 8 MCP servers as Claude. It gets Claude's list without `delegate` and `memweave`, plus a
  web fetch server.
- The alternatives gate took the value of `git clone --reference-if-able` and three other options for the download target. A
  folder there let the download through without a scan (found in the review of #1091).
- `delegate-trouble` told a session to report a broken backend when its own call was wrong: a folder that isn't there, a
  question too broad for agy's step limit, or an edit asked of the local model. 9 of 30 such messages in 14 days. It says now
  to fix the call.
