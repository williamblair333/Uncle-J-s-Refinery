## 2026-12-25: tests for CI's retries and agy's fetch server

- `tests/test_past_incidents_13.py` runs the workflow's own download steps with a network that fails. A new step that uses `curl` or `uv sync` must retry, or the test names it.
- `tests/test_agy_fetch_server.py` starts agy's fetch server in the real jail. CI skips it. The cause of the 2026-11-07 failure was never found; the server works in the jail now.
- The incident list is down to 13 without a control.
