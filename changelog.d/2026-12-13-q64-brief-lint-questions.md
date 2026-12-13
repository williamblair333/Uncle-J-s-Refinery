## 2026-12-13 — brief_lint: a question about a command is not a run request (q64)

- `scripts/delegate/brief_lint.py`: a sentence that ends in "?" and does not start with "Run" names a command without
  asking agy to run it ("(2) If a script does run `git push`, is the hook skipped?"). Imperative steps, numbered or not,
  still count. Bench over 852 real ask_agy briefs: 1 changed (a question, "Can agy run `just test` at all?").
