## 2026-12-12 — `just hygiene`: the engineering bar's hygiene rows, checked by script

- New `scripts/repo_hygiene.py` (stdlib, offline) and `just hygiene`. It checks licence, README, changelog, a build+test command, lint, CI with a test step, secret scanning (a tracked private key fails; public CA certificates don't) and `--version` for every repo under /opt/proj, or the paths given. `--json` and `--strict` are available. 10 tests.
