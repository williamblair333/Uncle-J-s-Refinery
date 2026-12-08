## 2026-12-08 — agy surface-write guard

- `features/antigravity/permissions.json` + `features/antigravity/agy_file_guard.py`: added data-driven `surfaces` matching (mirroring `hooks/discipline/edit-surface-guard.sh`, keeping its `/tmp` scratch and `tests/test_*.py` exemptions) on `write_file`, `edit_file`, and best-effort `run_command` writes, checking both lexical and realpath targets.
- Clearance: interactive sessions require `/tmp/premortem-cleared-<conversationId>` (regular file, non-symlink, owned by current user, `PRE-MORTEM-COMPLETE`, <= 2 h); headless `ask_agy(..., edits=True)` jobs require `/run/agy-surface-clear.json` with matching `root` covering both target realpath and `cwd` realpath.
- Token forgery protection: writes/edits/best-effort shell writes to `/tmp/premortem-cleared-*` and `/run/agy-surface-clear.json` are always denied.
- `scripts/ask_agy.py` + `features/antigravity/agy-jail`: `edits=True` jobs write the clearance JSON in the parent and ro-bind it at `/run/agy-surface-clear.json` with `root` set to the job's worktree realpath, cleaning up the temp file on exit.
- Added surface-guard, `ask_agy`, and `agy-jail` tests in `tests/test_agy_file_guard.py`, `tests/test_ask_agy.py`, and `tests/test_agy_jail.py`, and updated `features/antigravity/README.md`.
- Codex adversarial review (8 findings, 3 high) fixed: caller env injection, forgeable headless token, fd-based token reads, case-sensitive test exemption, more shell write forms.
