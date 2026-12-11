- New `hooks/guardrails/approval-gate.py` (not registered yet): a PreToolUse check that blocks a
  write/exec call when the session's authority came from text anyone can write (the agent room,
  an inbox, a prompt that hands authority to them) instead of William's own turn. Rules:
  A-william-line (an approval/imperative william line read from the room), A-phrase (a claimed
  grant in a room or inbox message's own voice), B (the human prompt defers authority to the
  room/handoff/inbox), C. Handoffs, changelogs, diffs, docs and quotes never count.
- `scripts/approval_gate_bench.py` replays transcripts streaming, with `--sample N` and per-rule
  top transcripts. Replay 2026-12-11 over 81,705 real write/exec calls: 70 would-block
  (A-william-line 4, A-phrase 62, B 4, C 0), all secondhand approvals; first draft was 5,714.
