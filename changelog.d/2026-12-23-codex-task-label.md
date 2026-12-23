## 2026-12-23 — Codex calls can say what kind of work they were

`ask_codex` takes an optional `task` (light, code, hard or review). It only labels the call in `state/delegate.jsonl`; it doesn't pick a model. Anything else is logged as empty, so prompt text can't end up in the log. This is the first step toward comparing the helper models by kind of work.

`docs/PRIORITIES.md`: cutting the context used at launch is now first. The offload measurement is done and its number moved to the item that needs it.
