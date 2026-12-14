## 2026-12-14 — Approval gate: long-turn scan

- Audit mode (#712) logged 11 `error` rows in its first hour, all from one long
  Refinery session whose last human prompt had scrolled out of the tail. In
  enforce mode every mutation of that session would have been denied.
- Fix: for mutations, the gate re-reads a doubling window until it sees a prompt,
  reaches the file start or hits `APPROVAL_GATE_MAX_SCAN_BYTES`. Replay of that
  transcript as it stood at 10:53Z: old code `error`, new code allows (0.2 s).
- Still audit-only. Read state/approval-gate-audit.jsonl again before enforcing.
