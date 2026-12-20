# flupkede/codesearch

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/flupkede/codesearch
- Stars: 113 (gh, 2026-12-20)
- Licence: Apache-2.0
- Last commit: 2026-12-20
- Source: discovered · Code intelligence (covered)

Multi-repo semantic code search MCP server in Rust — hybrid vector + BM25 retrieval, tree-sitter AST chunking, fully offline. For OpenCode, Claude Code, Cursor, and any MCP client.

## Take

Uncle J can find code by symbol name (jcodemunch) and by LSP references (serena), but it has no tool that finds code by what it does, such as 'where do we handle retry backoff' when the name is unknown.

codesearch is a single Rust binary that runs as an MCP server. It searches code by meaning and by keyword together, splits files along function and class boundaries, and can search several repos at once. By default it returns short summaries and fetches the full code only when asked, which keeps token use low. It runs embeddings on the local CPU and works offline after a one-time model download, so it adds search by meaning without replacing jcodemunch or serena and without taking over the runtime.

Risk: Its find-definition and find-usages tools repeat what jcodemunch and serena already do, and it needs its own index kept fresh. Without a clear routing rule it may sit unused or give answers that conflict with those tools.

Scores: tokens 4/5, accuracy 3/5, creativity 2/5, offline 5/5
