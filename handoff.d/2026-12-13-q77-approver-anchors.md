## 2026-12-13 — q77 approval log anchors

- Found by 3.5 proof row 15: the chain check alone passed an edited or removed newest row.
- William re-installs once after merge (setup --undo keeps the bot token and chat id; a new chain starts).
- Residual (RUNBOOKS): a compromised service can lie to verify; the Telegram copy is the backstop.
- Codex drafted; reviewed here. Review change: an anchor is checked at its own row, so later rows don't fail it.
- r2: re-install = `sudo bash ~/qfreinstall` (review/quality-framework/qfreinstall.sh, local). Archive + genesis together: genesis alone would hide a full rewrite.
