## 2026-12-14 — Approval gate: enforce for local-claude only

- Replay of the fixed gate over a week (118 transcripts, 13,801 write/exec calls):
  10 parity probes (true), 142 reads of one inbox request stamped "Approved by William"
  (QF manager 80, spore 62), 149 in the gate-design session and 10 from a business
  history line (false). Enforcing everywhere would stall headless workers, so only
  local-claude (Heretic, which acted on a room-only approval in parity) enforces.
  Claude sessions in the Refinery stay audit-only via .claude/settings.local.json.
- The stamp came from a hand-written request; CLAUDE.md now says requests name the
  sender instead of claiming William's approval.
