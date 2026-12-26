## 2026-12-26

- Added `scripts/tool_claims.py`: it checks what CLAUDE.md, AGENTS.md and the routing reference say about the munch tools against the installed packages. A test runs it, so an upgrade that makes a claim wrong fails CI. Exit code 2 means it could not check.
- Corrected five claims it found: `get_churn_rate` marks a shallow clone with `git_history`, not `churn_measurable`; that block also reaches a default install; results are never shortened behind an `auto_compacted` flag; the `kind` list lacked the six SQL kinds; one internal function had been renamed.
