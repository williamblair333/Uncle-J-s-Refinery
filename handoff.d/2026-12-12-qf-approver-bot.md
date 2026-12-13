## 2026-12-12 — QF 3.5: approval bot (code; William's setup run waits for this PR)

- Codex wrote the first version to a full spec. The worker review fixed three self-heal gaps (service exit +
  restart loop on Telegram down at boot, non-numeric chat-id, unreadable token) and re-owns kept bot files on
  re-install (undo deletes the group, so the gid changes).
- Checked: 81 pass on a real run (approver + setup + bot + doc claims). Red checks: with the figure guard off, 2
  guard tests fail; with the sender check off, the wrong-sender cases fail. telegram.py matches its pin after
  each restore.
- William's hands after merge: one setup run (manager held it), then the bot steps in RUNBOOKS (BotFather in the
  Telegram app, token + chat-id via sudo vim, restart).
- Gaps: no IP allow-list on the unit's network. The figure guard is a plain substring check, so a figure named
  like a word in the message (e.g. `a`) is always denied, which fails closed. The wrappers (qf-send etc.) are next:
  they must allow a socket read of up to 15 minutes.
