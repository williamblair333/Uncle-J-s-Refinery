## 2026-12-16 — q116 discipline hooks

- A new hook in `hooks/discipline/` needs a wiring block in `scripts/install-discipline-hooks.sh` (not
  install-reliability.sh any more) or a reasoned line in `config/discipline-hooks-unwired.txt`; a test enforces it.
- `just doctor` now names unlinked/unwired hooks; `--fix --check discipline-hooks` repairs them. Runbook:
  docs/discipline-hooks.md.
- Not covered: `.gitea/workflows/ci.yml`'s syntax loop doesn't list the new script (workflows need break-glass);
  the pytest suite runs `bash` on it, so a syntax error still fails CI.
