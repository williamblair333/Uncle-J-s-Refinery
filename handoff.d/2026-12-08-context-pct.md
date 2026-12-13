## 2026-12-08 — context % in every reply
- Status line records context % per session (state/context-pct/); a UserPromptSubmit hook injects
  "context N%" and at 70% (config/context-pct.json) asks for session-end + handoff + restart line.
- Deploy: `bash scripts/refinery-doctor.sh --fix --check context-pct` from the main checkout, then restart Claude Code.
