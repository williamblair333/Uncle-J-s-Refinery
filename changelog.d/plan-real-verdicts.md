## 2026-12-26

- `just delegate-plan` now also reads the verdicts recorded on real work. A model that got fewer than half of eight or more checked answers right in the last 30 days is passed over, and the pick shows its real count. Log lines without a call id are ignored.
- `ask_heretic` takes `task`, a label for the kind of work, so its answers count too. `ask_agy` and `ask_codex` also log the planner's kinds: extract, classify, lookup and reason.
