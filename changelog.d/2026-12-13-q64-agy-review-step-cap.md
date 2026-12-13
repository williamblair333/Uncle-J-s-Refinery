## 2026-12-13 — agy review jobs stop after 25 tool steps (q64)

- `scripts/ask_agy.py` `ask(max_tool_steps=)`: streams agy's events and stops it once it starts more distinct tool
  steps than the cap, returning the error and any `partial_response`. Uncapped calls keep the old path.
- `scripts/delegate/server.py`: `task="review"` passes `DELEGATE_AGY_REVIEW_MAX_STEPS` (default 25). On 12-06, 4 of 7
  reviews spent the whole 500 s writing and running probe scripts and returned nothing.
