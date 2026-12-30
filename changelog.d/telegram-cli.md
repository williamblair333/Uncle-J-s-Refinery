## 2026-12-29

- **Added:** `just telegram list | check | chat-id | send | set-token`: the daily chores for our Telegram bots without the phone. Tokens stay in their settings files and are never printed. `check` fails when a token is refused, when you have blocked the bot, or when messages pile up unread.
- **Docs:** the guard off-switch runbook names `pipe-to-shell-guard` too.
- **Corrected:** the kill-switch row in `STANDARDS.md` is partial again. Four hooks from the upstream guardrails template still have no off switch.
