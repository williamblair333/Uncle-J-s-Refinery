## 2026-12-08 — approval rule now in always-loaded instructions
- Deploy after merge: `just doctor --fix` (CLAUDE.md) and `bash features/antigravity/install.sh` (agy rules), then rerun the parity approval probe (state/agent-chat/parity/run_parity.py).
- Codex still has no global instructions: ~/.codex/AGENTS.md and hooks.json are 0 bytes since 11-27; separate Codex-parity PR.
- CLAUDE.md now has `<!-- claude-only -->` regions: text there never reaches agy. Put Claude-specific additions inside one to protect agy's 24,000-char cap.
