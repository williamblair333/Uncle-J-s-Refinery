## 2026-12-16 — doctor checks every discipline hook is linked and wired (q116)

- New doctor check `discipline-hooks`: every `hooks/discipline/*.sh` (minus `config/discipline-hooks-unwired.txt`)
  must be linked into `~/.claude/hooks/discipline/` and named in settings.json. `--fix` runs the installer's own code.
- `install-reliability.sh`'s discipline section moved byte-for-byte into `scripts/install-discipline-hooks.sh`,
  which the installer sources and the doctor runs.
- Fix: edit-surface-guard, grep-guard and push-guard are now wired one by one; before, all three were skipped once
  any discipline hook was wired, so a host that lost one never got it back.
- Codex r1: settings.json temp files are made beside it (atomic rename, not a cross-filesystem mv from /tmp);
  doctor checks each hook under the event its installer block uses; `--fix` prints FAILED when the installer fails.
- Post-merge re-runs the installer when `hooks/discipline/` or the new script changes.
- `chance-check.sh` (failed its bench) and `pipe-to-shell-guard.sh` (wired by repoint-pipe-guard.sh) are listed as
  intentionally unwired.
