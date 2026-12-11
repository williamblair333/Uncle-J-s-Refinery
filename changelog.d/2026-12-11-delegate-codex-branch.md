- `ask_codex` takes `branch=`: the wrapper validates it and creates or switches to it on the
  host before Codex starts (the jail keeps `.git` read-only), refusing over uncommitted work.
- `ask_codex` results carry `sandbox_blocked` (failed escalations, read-only `.git`, missing
  tools on PATH, blocked sockets) with a hint to run the checks yourself; `ok` is unchanged.
- `ask_agy` with `task="review"` defaults to 600 s (`DELEGATE_AGY_REVIEW_TIMEOUT`), and a run
  that overruns its process timeout returns `partial_response` when agy streamed text.
