## 2026-12-23 — A planner that picks the helper model for a piece of work

`just delegate-plan` works on real files (`docs/DELEGATION-CARDS.md`, "Let the planner pick"). After each `just delegate-bench` run, `just delegate-plan --update-scores` copies the results into `config/delegate-cards.json`. Next: score the models not measured yet, then use the planner on real work and count what comes back right.

`gemini-4-neon-high` is scored too (6 of 6, no better than Flash).
