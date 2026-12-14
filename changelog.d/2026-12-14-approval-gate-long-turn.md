## 2026-12-14 — Approval gate handles long turns

- When the transcript tail holds no human prompt (a long autonomous turn), the
  gate now looks further back, doubling the window up to
  `APPROVAL_GATE_MAX_SCAN_BYTES` (default 64 MiB), instead of reporting an error.
  Found by the first hour of audit mode: one 18 MB session logged 11 errors.
