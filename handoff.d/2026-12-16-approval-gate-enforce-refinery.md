## 2026-12-16 — Approval gate enforcing in Refinery sessions

- Refinery Claude sessions enforce the approval gate (local `.claude/settings.local.json`). Read `state/approval-gate-audit.jsonl` rows with `mode: "enforce"` after a few days, especially from overnight headless jobs. Any false block: revert the word `enforce` to `audit` in that file, then fix the rule.
- local-claude sessions in the Refinery log each deny twice (two registrations). Count by session_id + second.
- Reverting the project file to audit leaves local-claude enforcing (its own settings).
