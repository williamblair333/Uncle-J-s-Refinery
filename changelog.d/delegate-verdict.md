- Delegate tools now return the same `call_id` they log in `state/delegate.jsonl`.
  Use `delegate_verdict` to record whether the answer passed your check.
  Verdicts go to `state/delegate-verdicts.jsonl`. The original `ok` still tracks replies.
