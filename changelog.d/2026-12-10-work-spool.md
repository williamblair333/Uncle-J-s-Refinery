- Added an opt-in Telegram `/work` spool and a one-job drainer for the agent
  user's clone. The gateway keeps its inline route by default. The drainer
  validates the writer UID and returns a scanned, escaped Telegram reply.
