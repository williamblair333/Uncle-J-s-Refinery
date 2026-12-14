## 2026-12-14 — Approval gate enforced for local-claude

- `just local-claude` registers the approval gate in enforce mode in its
  `--settings` file (`LOCAL_CLAUDE_APPROVAL_GATE=audit|off` to change).
- CLAUDE.md: cross-project requests never say "approved by William"; they name the
  sending session.
