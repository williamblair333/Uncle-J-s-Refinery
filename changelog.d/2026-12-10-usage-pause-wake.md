- The context-pct status line now also records Claude's subscription usage (5-hour and weekly percentages and
  reset times, from Claude Code's `rate_limits`). The prompt hook shows it on every prompt. Past
  `usage_pause_pct` (5h 90, 7d 97) it tells the session to hand bounded work to agy, write its handoff, tell
  the partner session, set a one-shot wake at reset + `wake_delay_seconds`, and stop starting new work.
  Without `rate_limits` (API-key login, before the first response) nothing changes.
