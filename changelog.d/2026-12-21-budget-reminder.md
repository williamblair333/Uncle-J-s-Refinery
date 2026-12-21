## 2026-12-21 — The self-work budget reminds instead of blocking

- **Changed:** after 20 tool calls without delegating, `self-work-budget.sh` now adds a short reminder and lets the call through. It used to refuse the call. From 2026-12-07 to 12-21 that refusal fired 856 times: 531 times the session sent the same command again, and 56 times it delegated next. The hook makes no permission decision, so normal permission prompts still apply. The log records `remind` where it recorded `deny`, so delegation before and after can be compared.
