## 2026-12-26: one more past incident has a test

- `hooks/discipline/stall_guard.py` has a sixth rule, session-kill. 11 past incidents are left without a control in `bench/incident-controls.md`.
- The rule finds sessions by the process name `claude`. If a release changes that name, `test_a_real_session_is_still_called_claude` fails when it's run inside a session.
- Codex and Gemini each reviewed it; all seven findings were real, and each has a test. The planner (`just delegate-plan`) picked Gemini.
