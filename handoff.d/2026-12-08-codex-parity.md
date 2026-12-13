## 2026-12-08 — Codex parity installer
- Install needs William's OK: `just codex-install` (CODEX_HOME=~/.codex). Then restart Codex sessions and rerun `python3 state/agent-chat/parity/run_parity.py codex`.
- Live hook trust (does Codex prompt to trust a new hook?) is unverified.
- 2026-12-11: agy-004 bypasses fixed (absolute denies, cd, writers, guard dir). Guard is a guardrail on top of the Codex sandbox, not a boundary; plain Bash forms only (runbook lists them).
- 2026-12-11 (agy-007): Codex Bash guard is now fail-closed: a command that names a guarded path passes only if every segment (wrappers peeled) is on a read-only allowlist.
- 2026-12-11 (agy-008): unknown wrapper flags fail closed; running a surface script (chat.py, check_source.py) is not a write; Bash surface edits pass with interactive clearance (protected/token/deny never); reader flags widened.
- 2026-12-11 (agy-009): sed is opaque unless a numeric print range or a plain in-place substitution (needs clearance); awk/gawk/mawk opaque. agy LGTM after this.
