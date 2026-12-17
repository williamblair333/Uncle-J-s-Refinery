## 2026-12-17 — Hook logs can move for a second user (UJ_HOOK_LOG, UJ_HOOK_STATE_DIR)

- Every hook that writes `state/hook-blocks.log` now honours `UJ_HOOK_LOG`; precedence is the hook's own `*_LOG` variable, then `UJ_HOOK_LOG`, then today's path. Unset changes nothing.
- `delegate-trouble` keeps its JSONL and notification marks in `UJ_HOOK_STATE_DIR` (or `UJ_HOOK_LOG`'s directory), never in the plain-text log, so `--recovered` still parses it.
- Why: Stage 1 X1 moves governed sessions to the `agent` user, which runs the hooks from its own clone and can't write the main checkout's `state/`.
- Implementation: 14 log writers in hooks/, scripts/session_edit_guard.py, scripts/preflight_gate.py and features/dcup/dcup_guard.py.
