## 2026-12-14 — the 7 folded skills removed (QF 4.2)

- Deleted (William approved 12-06; content folded into targets by #549): agent-harness-backend-adoption-eval,
  polling-bot-age-filter-fix, polling-bot-offset-freeze-diagnosis, readme-sync, stale-pending-memory-guard, terse-reply,
  grill-me. docs/SKILLS.md regenerated; README tree, frontmatter-standard examples and prior-art-check links updated.
- Scout: EVAL_SKILL is library-backend-adoption-eval for every find (the harness method lives there now); a test
  checks the path exists.
- After pull: run `scripts/skill-link.sh` to prune the dangling ~/.claude/skills links.
