## 2026-12-08 — agy file guard: secret-file and .git/ denies for interactive agy

- `features/antigravity/agy_file_guard.py`: an Antigravity `PreToolUse` hook. It enforces the `permissions.json` denies that agy's `settings.json` can't hold (`**/.env`, `*secret*`, `*creds*`, `id_rsa*`, `id_ed25519*`, writes into `.git/`). Covers `read_file`, `write_file`, `edit_file`; `run_command` is best effort. Fails closed. Reviewed by Codex in the agent chat room.
- `features/antigravity/install_hooks.py` (step 6 of `install.sh`): copies the guard and its policy into `~/.gemini/config/refinery-file-guard/` and adds the hook to `~/.gemini/config/hooks.json`. Other hooks are kept; re-runs change nothing; `--uninstall` undoes it.
- 104 new tests.
- Codex review hardened the installer: absolute config dir, the source guard is validated before install, `hooks.json` mode is kept (0600 when new), and a `refinery-file-guard` group someone else wrote is refused.
