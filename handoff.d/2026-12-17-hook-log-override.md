## 2026-12-17 — UJ_HOOK_LOG for agent sessions (X1)

- Hooks accept `UJ_HOOK_LOG` and `UJ_HOOK_STATE_DIR` (docs/RELIABILITY.md). The X1 run-file sets them in the agent sessions' settings; bill's setup is unchanged.
- Tests: `tests/test_hook_log_override.py` (routing for each writer; delegate-trouble recovery with a mixed log).
- Changed writers are listed in docs/RELIABILITY.md next to the two variables.
