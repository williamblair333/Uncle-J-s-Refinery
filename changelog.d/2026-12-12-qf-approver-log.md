## 2026-12-12 — QF approval service: decisions and a hash-chained action log (code only)

- `scripts/qf_approver/service.py`: unix-socket service. publish, print and wipe are `blocked`; send asks an
  approval channel (none yet, so `denied`); spend over the cap is `denied` without asking. Every valid request
  writes one log line; invalid ones log nothing.
- `scripts/qf_approver/log.py`: append under flock; each line carries `prev`, the sha256 of the line before.
  `scripts/qf_approver/cli.py verify|summary` walks the chain. Log, lock 0600; socket 0660; state folder 0700.
- Not installed: the `qf-approver` user, unit and Telegram channel come later. RUNBOOKS "QF approval service".
