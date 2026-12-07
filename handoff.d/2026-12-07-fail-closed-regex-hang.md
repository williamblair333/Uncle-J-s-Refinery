## 2026-12-07 — Incident: hooks_fail_closed.py regex hang after #603

After #603 merged, the post-merge `install-reliability.sh` ran `hooks_fail_closed.py --apply` on the live `~/.claude/settings.json`; it spun at 100% CPU for 17 minutes in `WRAPPER.match` (nested quantifiers) and was killed. The live settings were not changed: no apply-history file was written (the history is written before any replace) and the file's mtime is still 2026-12-05. The installer printed "complete" anyway. Fixed: linear WRAPPER, a 30 s alarm and a 64 KiB command cap in the tool, a 60 s timeout plus exit-code check and non-zero installer exit. `test_non_wrapper_test_commands_parse_fast` fails on the old expression (timeouts) and passes now.

The 30 s alarm is armed only when the tool runs as a script: tests that call main() in-process otherwise caught a stray SIGALRM 30 s later in an unrelated test.
