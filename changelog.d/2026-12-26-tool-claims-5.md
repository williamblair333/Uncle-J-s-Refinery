## 2026-12-26

- `CLAUDE.md` told every session to pass `paths=` to jdocmunch's `index_local`, or new directories would be missed. It's the other way round: a plain call walks everything, and `paths=` indexes only what it lists while `coverage_complete` still says true. Corrected there and in `docs/ROUTING-REFERENCE.md`, with three smaller corrections about the same tool.
- `bench/tool-claims.toml`: 14 more sentences about the docs tools are checked against the installed jdocmunch.
- 15 more about jcodemunch's setup, search and session tools. `docs/ROUTING-REFERENCE.md` said `resolve_repo` is a constant-time lookup; it reads the list of indexes first.
