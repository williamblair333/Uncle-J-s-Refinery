## 2026-12-29

- **Added:** the four hooks from the guardrails package (`rm-root-guard`, `exfil-guard`, `bypass-flag-guard`, `scan-commit`) can each be switched off with one file, like our own guards (`docs/discipline-hooks.md`, "Switch one off"). `install-guardrails.sh` sets this up, and `scripts/upstream_guard_switches.py` does it on a machine that already has them; `--undo` takes the switches out again.
- **Changed:** the health check says so when a switch file exists for one of these four but the hook doesn't look at it yet.
