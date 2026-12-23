## 2026-12-23 — A planner that picks the helper model for a piece of work

`just delegate-plan --kind review --level 3 src/a.py` says which helper model to use, from the delegate bench's measured results, and groups the files so each piece fits the model's window. It passes over a model that got fewer than three in four right on that kind of work, can't take private work, can't browse when that's needed, or has no room for a file, and prints the reason. `--failed heretic` moves up to the next model. It asks no model anything. Limits and scores are in `config/delegate-cards.json`.

`docs/DELEGATION-CARDS.md` also has a card for `gemini-4-neon-high`: 6 of 6 on the hard questions, the same as Gemini Flash, and slower on four of them.
