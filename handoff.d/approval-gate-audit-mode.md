- Approval gate audit rollout (gate-audit worktree). Not registered yet; Claude registers it in audit mode after merge (William delegated the call 12-11).
  Review one day of would-be denials using `docs/approval-gate.md`, then set
  `APPROVAL_GATE_MODE=enforce` in the hook command. Audit allows even on log failure.
  A typo in the mode enforces and flags logged denials with `mode_invalid=true`.
