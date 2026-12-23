## 2026-12-23 — A bench for which helper model gets which work right

`just delegate-bench --model heretic` asks a helper model 24 questions with known answers, four for each kind of work: pulling out fields, sorting into labels, finding facts in a long text, writing code, reviewing code and reasoning. It reports right answers out of answers given, and counts missing replies, and right answers in the wrong format, apart from wrong ones. An interrupted run picks up where it stopped. Code a model writes runs in a sandbox with no network and no home folder.

Four questions per kind is a small sample: a low score is a reason not to send that work, a full score isn't proof.

`docs/DELEGATION-CARDS.md` has the first result: Codex 23 of 24, Heretic 13 of 24, Gemini Flash 6 of 6 on the hard ones, and what to send each. `ask_local` on this machine is Heretic too, so the Heretic card covers it.
