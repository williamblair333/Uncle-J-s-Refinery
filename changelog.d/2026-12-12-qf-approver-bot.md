## 2026-12-12 — QF approval service: Telegram approval bot (3.5)

- `scripts/qf_approver/telegram.py`: a separate bot owned by the qf-approver user. Sends and spends under the cap
  wait up to 15 minutes for `/approve CODE` or `/deny CODE` from William's private chat (chat id and sender id must
  both match). The code is the item's first 12 hex plus a random nonce, so old approvals can't be replayed. The
  backlog is skipped at start. The message never names the figure, and a guard refuses to send one that does.
- Self-healing: Telegram down at boot, or bad or unreadable bot files, never stop the service. It denies until
  the channel works.
- `service.py`: `--approval-dir`; a new `show` socket op. `scripts/qf_approver/approve.py show CODE` looks an item
  up locally before approving.
- Unit: network allowed (AF_INET/AF_INET6) for the Telegram API; `--approval-dir /etc/qf-approver`; re-pinned. Setup
  installs `telegram.py`, and on a re-install it gives kept bot files to the new group.
