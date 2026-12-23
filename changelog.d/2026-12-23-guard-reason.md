## 2026-12-23 — The write guard says why it refuses a session that has clearance

A session with a valid pre-mortem clearance could still be refused when its shell command held a wildcard, even the `*` in code like `a * b`, and was told to run the pre-mortem it had just run. The refusal now says the clearance is valid, why this command is refused, and to use the Write or Edit tool. What gets refused hasn't changed.
