## 2026-12-14 — stack-alerts poll: off bill only the PR path runs (QF f6)

- `scripts/stack-alerts-poll.sh`: with STACK_ALERTS_PR_MODE=0 and a job user other than bill, an approval is refused
  ("Upgrade refused: as <user> only the PR path is allowed"). A `uv sync` in agent's own clone would report an upgrade while
  William's live stack stayed put.
- docs/RUNBOOKS.md "Stack-alert upgrades": the cutover (QF f6 run 2), the by-hand steps and the undo.
