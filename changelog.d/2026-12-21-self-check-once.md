## 2026-12-21 — The self-check stops re-checking old text

- **Cause:** the `self-check` Stop hook counted everything written since William last typed. Messages from other
  sessions didn't reset the count, so once a session passed 1,500 characters, every later stop ran the check
  again, even after a one-line reply.
- **Fix:** only text written since the last check counts. Turns woken by another session, a notice or a heartbeat
  need 2,500 characters (`SELF_CHECK_WOKEN_MIN_CHARS`); turns William typed keep 1,500.
- **Replayed on real transcripts, 2026-12-06 to 12-21:** 1,123 checks become 655 (42% fewer). Of 13 turns where
  William's own "check yourself" found an error, the new code fires on 11 and the old code on 10.
- **Cost:** some short status replies to other sessions no longer get checked. The weekly L5 limit will show a
  higher correction rate, because fewer empty checks dilute it.
