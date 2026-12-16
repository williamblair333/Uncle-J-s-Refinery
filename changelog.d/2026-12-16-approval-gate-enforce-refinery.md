## 2026-12-16 — Approval gate: enforce in Refinery Claude sessions; enforce mode logs

- **Changed:** enforce mode now appends each denial to `state/approval-gate-audit.jsonl` (`mode: "enforce"`), so false blocks stay countable. Before, only audit mode logged. A failed append warns on stderr and still denies. Tests point the log at a temp file.
- **Decided:** Refinery Claude sessions move from audit to enforce. Audit data from 2026-12-14 12:02Z to 12-16: 3,056 tool calls, 46 sessions, 47 inbox-touching calls, 2 would-be denials (both parity-kit approval probes), 0 false. The registration lives in the gitignored `.claude/settings.local.json`; `docs/approval-gate.md` records where the gate runs and how to revert.
- **Fixed (review):** a `_log` that raises (e.g. stderr closed) can no longer skip the deny in enforce mode. Docs: undo names both registrations.
