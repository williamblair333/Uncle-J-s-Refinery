## 2026-12-28: regent mode, step 2 of 3

- `qf_merge.py` asks `regent.py` only when a critical PR has no web approval. A fault there can't stop a web approval.
- The signature is read from review comments, not issue comments: the bot's Gitea token may not read issues.
- A request for changes with no date (or year 1) counts as later than any signature.
- Not live yet. Missing: the signing script, making the keys, the runbook, and `regent.py`, `regent.allowed_signers` and
  `regent-telegram` in the installer (`qfmc.py`).
