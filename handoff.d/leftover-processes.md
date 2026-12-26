## 2026-12-25: processes left behind by tests

- `tests/conftest.py` looks for them after the last test, waits two seconds for the ones that are ending, and doesn't kill what is left.
- The July upgrade incident (2026-07-31) is linked to the lock-drift check. Nothing broke that day, but the notes warned that a `uv.lock` committed without a sync leaves the installed packages old for good. The healthcheck reports exactly that.
- The incident list is down to 19 without a control.
- Its first full run found two tests that left something running. One was a real bug in `scripts/preflight_gate.py` (fixed, see the changelog; seen with a stand-in process, not with a real suite), the other only the test. If Claude Code ends the hook with KILL instead of TERM, the check still runs on.
