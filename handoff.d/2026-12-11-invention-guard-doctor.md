## 2026-12-11 — invention guard self-heals through refinery-doctor

`scripts/invention_guard_install.py` (`check` / `install`) now owns the invention-guard symlink and its PreToolUse entry. `install.sh` section 5b2 and `just doctor --fix --check invention-guard` both call it, so the two can't drift; `just doctor` reports a lost symlink or entry as a migration. It never deletes a regular file at the link path (`blocked`) or rewrites a settings.json that isn't a JSON object (`unreadable`); install.sh warns on those instead of aborting.

- Tests: `tests/test_doctor_invention_guard.py` (10, temp CLAUDE_HOME only), including byte-level parity of the added entry with the old inline 5b2 at 1dea435. Mutants checked: has_entry always False → 7 red; blocked branch removed → 1 red.
- CI fix: the parity test pins the old 5b2 entry as a literal (CI clones shallow, so `git show 1dea435` failed).
- Runbook "Invention guard": install by hand step by step; `INVENTION_ROOTS_FILE` is for tests (a launch-time override is no weaker than the off switch); a failure before `main()` exits non-zero, which Claude Code treats as allow.
