## 2026-12-12 — QF 3.5 step 1b: approval service code (not installed)

- `scripts/qf_approver/` (service, log, cli) + `tests/test_qf_approver.py`: 44 passed on a real run (Codex's
  sandbox can't bind unix sockets, so it skipped the listener test; run it yourself).
- Review fixes (each with a test red on the first draft): an exception in `ask_human` now denies and logs
  instead of dropping the request; `wrapper` must be a short name (the log may go off-site); `item_sha256` must be
  lower-case; log and lock are created 0600; the socket is bound under umask 0117 so it's never wider than 0660.
- Smoke run 12-12: publish → blocked, send → denied, spend $0 → denied (no channel); verify ok, 3 lines.
- Next: the `qf-approver` user/unit setup script with undo (William's sudo), the approval channel (separate
  Telegram bot owned by qf-approver; the message carries no figure name), then the wrappers and the proof rows.
- Gap: `ask_human` is a stub that always denies; spend under the cap still asks a human by design ($0 is automatic).
