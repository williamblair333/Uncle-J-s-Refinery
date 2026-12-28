## 2026-12-28

- qfwatch: an idle session that wakes no longer gives a false "stale sample" fault. The fault now needs the session to keep writing its transcript for `stale_grace_seconds` with no new sample. Before, one tick between the wake and the first status line was enough (seen 13:07:25 on the worker, under 2 seconds after it woke).
