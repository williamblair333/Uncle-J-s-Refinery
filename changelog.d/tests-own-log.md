## 2026-12-27

- The test suite no longer writes fake calls into `state/delegate.jsonl`, `state/delegate-verdicts.jsonl` or the ask_local log. About 80 rows from tests had been counted as real, successful agy calls between 2026-11-07 and 2026-12-17.
- Nor can a test mark a model as out of quota in the live `state/agy-quota.json`, which could make real calls skip it for an hour, or write fake refusals into the approval gate's log.
