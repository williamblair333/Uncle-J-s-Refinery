## 2026-12-26: docs search by meaning

- Tried with the new lock in an environment and index of their own, on 1,274 files and 9,222 sections: first index 114 s, a repeat 12 s, every section embedded. With no network and no model, indexing still succeeds, says so, and search stays word-only; each such run then takes about 25 s.
- The first index of each project after the merge takes longer. For a large folder, run `jdocmunch-mcp index-local` in a shell: an MCP client may time out.
- After the merge and the next venv-sync: `just recall-bench`, both docs tracks.
