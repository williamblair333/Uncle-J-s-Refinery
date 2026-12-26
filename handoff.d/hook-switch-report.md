## 2026-12-25: hooks that are switched off

- `scripts/hook_switches.py` reads the guards' switch files, the `X=off` settings and `disableAllHooks`; the healthcheck prints what it finds. `scripts/session-start-autofix.sh` already warned about switch files at session start in this repo. New are the settings, `disableAllHooks`, misspelt names, and asking at any time.
- Left for the kill-switch standard: nine hooks still have no switch (listed in `docs/discipline-hooks.md`).
