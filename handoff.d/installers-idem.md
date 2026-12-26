## 2026-12-26: installers-idempotent standard met

- `just idempotence-gate` runs every feature installer twice. The four that once wrote this machine's path into tracked files were already fixed; the note in `STANDARDS.md` was old.
- One more past incident has a test (the Telegram helper with a missing key): 12 are left in `bench/incident-controls.md`, most about other hosts.
- `install.sh` needed `$USER`; the gate now runs it without.
