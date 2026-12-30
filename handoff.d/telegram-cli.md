## 2026-12-29: Telegram chores from the terminal

- `just telegram` is tried against a fake Telegram server only. The first live run is William's: `just telegram check`, since sessions are kept out of the settings file.
- `check` shows "typing…" in the chat for a moment; that's how it notices a blocked bot without sending a message.
- Not built: creating and deleting bots. Telegram's managed bots (Bot API 9.6) can create bots from a link and rotate their tokens, without a user login on disk. It needs William to switch on "Bot Management Mode" for one bot in BotFather.
- The kill-switch standard isn't done, though #1069 said so: rm-root-guard, exfil-guard, bypass-flag-guard and scan-commit.sh come from the upstream template without a switch. Upstream's merge drops only exact duplicates, so a changed entry comes back beside itself on each install.
