## 2026-12-21 — answer-first no longer blocks a session that did reply (q163)

- **Cause:** Claude Code writes a message's records to the transcript about 90 ms after its PreToolUse hooks start,
  so the hook looked before the reply was there. Measured with a throwaway hook on 2.1.353: 13 of 13 calls landed
  after 84 to 94 ms, including replies that had finished streaming 8 seconds earlier.
- **Fix:** before refusing, the hook waits up to 2 seconds for the call's own record, then judges again. Calls it
  wouldn't refuse don't wait.
- **Limit:** if a later Claude Code writes the record only after its hooks finish, the old false block returns. The
  refusal then says the call was not in the transcript.
