## 2026-12-26

- `post-upgrade-mcp-integration` told sessions to edit `~/.claude/CLAUDE.md`, a copy that the next deploy overwrites. It now runs `scripts/tool_claims.py` and changes the repo's documents by pull request.
- Three skills no longer start by themselves, because sessions used them 0 or 1 times in three months: `manager-merge-and-handoff-loop`, `review-queue-triage`, `stack-not-at-head-remediation`. Typing `/name` still works.
- `bench/skill-red-green`: every skill the model can start by itself now has a recorded run with and without it.
