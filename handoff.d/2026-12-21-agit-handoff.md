## 2026-12-21 — AGit PR handoff

- AGit handoff from bill to agent. From any checkout, run the Refinery's
  `scripts/agit_handoff.py` with Python 3.11+, `--title T --body-file F --dry-run`.
  Check the base SHA if fetch warned, then omit `--dry-run` to send.
  Tests use a stub mailer.
