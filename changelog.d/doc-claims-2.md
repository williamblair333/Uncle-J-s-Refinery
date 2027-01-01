## 2027-01-01

### Added
- 78 more README.md sentences are tied to the code that makes them true (`bench/tool-claims.toml`): ports, log files, tool
  names, installer steps, the failure names and fixes in the troubleshooting table.
- A test fails when README.md's troubleshooting table names a failure that `healthcheck.sh` never reports.

### Fixed
- README.md said `promote <id>` lets Claude choose the scope and asks you to confirm. It installs the skill for every
  project at once.
- README.md's troubleshooting table named three failures the health check doesn't report (`memweave-store-empty`,
  `stack-not-at-head`, `trace-api`) and gave the wrong fix for `docker-down`.
- README.md named a `/health` command that nothing installs. It gives `./healthcheck.sh --full` now.
- README.md's list of delegate tools left out `ask_codex`, `ask_agy_packet` and `delegate_verdict`, and it said
  `just vault list` shows names only. It shows each item's id and address too, never a password.
- README.md's Quick start, step 5 and troubleshooting told people to copy `CLAUDE.md.merged`, a file that was deleted from
  the repo. `install.sh` installs the policy itself; README.md gives the doctor's `claude-md-sync` check to do it again. The
  leftover line in `.gitignore` is gone too.
- README.md said `prerequisites.sh` supports only Debian and Ubuntu. It knows four more package managers, untested.
