## 2026-12-26: the agent docs are checked against the installed tools

- `.venv/bin/python scripts/tool_claims.py` takes 6 seconds; exit 2 means it could not check. When it fails after an upgrade: reread the code it names, correct the document, then the entry in `bench/tool-claims.toml`. Don't delete the entry.
- 21 sentences are tied to code. Next: more sentences from the routing reference, most-used tools first. serena, duckdb and context7 aren't covered.
