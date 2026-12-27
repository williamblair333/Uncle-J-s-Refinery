## 2026-12-26: the planner reads verdicts from real work

- Why: the bench has one to three questions per kind and level, while the call log holds 45 checked Codex reviews. On this machine's log the change rules Codex out for code (4 of 9 right) and keeps it for reviews (33 of 45).
- The bar is `min_real` and `min_real_accuracy` in `config/delegate-cards.json`. Missing replies don't count: they cost time, not a wrong answer.
- Dropped: a log field saying the planner chose the model. Sessions ran the planner on real work about four times in three days, so it would have counted almost nothing.
- Next: name the planner in the verifiable-task skill, with a baseline run first (skills-red-green).
- An outside review found one gap, fixed: a verdict or call without a call_id is ignored.
- `ask_heretic` calls had no kind of work in the log, so Heretic could never be passed over (found by the agent's review). It now takes `task`, all three helpers accept the planner's kinds as a label, and the planner prints what to pass. Heretic's older calls stay uncounted. Sessions pick the new parameter up at their next start.
