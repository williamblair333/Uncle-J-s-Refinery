## 2026-12-19 — sandbox-run works with a standalone uv

- On a host where uv is the standalone binary at `~/.local/bin/uv` (tc-vmh-01), `sandbox-run` asked bwrap for a symlink on top of it, so every sandboxed agy code run failed ("destination exists and is not a symlink"), and 8 tests failed there, blocking pushes. It also bound all of `~/.local` (state, logs) read-only as uv's "tool dir". Now the tool dir is bound only for a pipx-style venv and the symlink is skipped when uv already sits there. dma64's pipx uv gets the same arguments as before.
- Tests: `tests/test_sandbox_run.py::test_uv_runs_and_local_state_stays_hidden` (standalone and pipx layouts, fake HOME, a canary in `~/.local/state` stays hidden).
