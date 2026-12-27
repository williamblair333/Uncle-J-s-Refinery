## 2026-12-26: Codex reviews at high effort

- **Changed:** `ask_codex` runs Codex at high reasoning effort, except for `task="light"`. At its own default it answered most short code reviews without thinking: it found 25 of 34 planted bugs, against 32 of 34 at high, for about 500 more output tokens and 9 more seconds a question. `DELEGATE_CODEX_EFFORT` sets another level; empty means Codex's default.
