- Added an opt-in Telegram `/work` spool and a one-job drainer for the agent
  user's clone. The gateway keeps its inline route by default. The drainer
  validates the writer UID and returns a scanned, escaped Telegram reply.
- r2 (agy review): the drainer refuses to run from a path the agent can write (read-only install + system unit with User=agent); no tokens in claude's env; output to temp files with a timeout backstop and process-group kill; replay closed (agent-owned receipts, max age, seen-id ledger); notify curl bounded to 25 s; reply capped after escaping. Residual: same-uid token exposure needs a separate notify identity.
