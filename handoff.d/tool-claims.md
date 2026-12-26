## 2026-12-26: the agent docs are checked against the installed tools

- `.venv/bin/python scripts/tool_claims.py` takes 6 seconds; exit 2 means it could not check. When it fails after an upgrade: reread the code it names, correct the document, then the entry in `bench/tool-claims.toml`. Don't delete the entry.
- 42 sentences are tied to code, 21 of them from the most-used tools in the routing reference. Next: the rest of the reference, by section. serena, duckdb and context7 aren't covered.
- Without the munch packages only the file itself and its sentences are checked, not the code behind them. CI has the packages.
