- `just doctor` now checks the invention guard (`--check invention-guard`) and `--fix` reinstalls a lost
  symlink or PreToolUse entry. `scripts/invention_guard_install.py` is the one installer, shared with
  install.sh 5b2. It never deletes a regular file at the link path or rewrites malformed settings, and it
  writes through a symlinked settings.json. Runbook "Invention guard" gains by-hand steps and two limits.
- Fixed the invention-guard parity test for shallow CI clones.
