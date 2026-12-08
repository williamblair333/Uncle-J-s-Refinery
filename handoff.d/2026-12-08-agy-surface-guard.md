## 2026-12-08 — agy surface-write guard ready for review and reinstall

- Implemented on branch `agy/surface-guard` (uncommitted): `permissions.json` `surfaces` config, `agy_file_guard.py` surface + clearance + token-forgery checks, `ask_agy.py` + `agy-jail` `/run/agy-surface-clear.json` ro-bind for `edits=True` jobs, tests, and `features/antigravity/README.md` updates.
- After merging, re-run `bash features/antigravity/install.sh` (or `python3 features/antigravity/install_hooks.py`) so `~/.gemini/config/refinery-file-guard/` gets the updated `agy_file_guard.py` and `permissions.json`.
- Note: inside this jailed worktree, `python3 -m pytest` could not run because system `python3` has no `pytest` and `.venv` symlinks outside the worktree; run `python3 -m pytest -q tests/test_agy_file_guard.py tests/test_ask_agy.py tests/test_agy_jail.py` from the main checkout after review.
- Residuals shared with Claude's guard (Codex review 12-08): check/write TOCTOU, hard links, worktrees under /tmp. Real fix would be a trusted writer; not built.
