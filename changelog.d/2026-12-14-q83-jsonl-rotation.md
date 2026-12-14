## 2026-12-14 — every state jsonl feed rotated or exempt with a reason (QF q83, part B)

- `config/state-rotation.txt` rotates four more append-only feeds (referee, local-claude, approval-gate-audit,
  agy-denials; 5M, 6 kept). Every other feed the code names is listed as `# exempt <path>: <reason>`.
- `tests/test_state_jsonl_coverage.py` fails when code names a `state/*.jsonl` that is neither rotated nor exempt.
- RUNBOOKS "State rotation": how to move a feed from exempt to rotated, and read a rotated feed by hand.
