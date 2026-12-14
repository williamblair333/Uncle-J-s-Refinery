- The approval gate now defaults to audit mode. It logs would-be denials to
  `state/approval-gate-audit.jsonl`. Set `APPROVAL_GATE_MODE=enforce` to block them.
