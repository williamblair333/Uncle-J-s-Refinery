# magicstack-llp/zim-pro

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/magicstack-llp/zim-pro
- Stars: 10 (gh, 2026-12-21)
- Licence: GPL-3.0
- Last commit: 2026-11-17
- Source: discovered · Docs and library documentation retrieval (covered)

Offline AI knowledge base. Read, search and ask your own library of ZIM files (Wikipedia, Stack Exchange, DevDocs, the Kiwix catalog) with a local or hosted model, get cited answers, keep books updated, and serve it all to LLM apps over MCP.

## Take

Uncle J's only third-party docs source, context7, is a hosted service, so there is no offline library documentation when that vendor or the network is down.

Zim Pro is a self-hosted server that indexes downloaded ZIM files (DevDocs, Stack Exchange, Wikipedia and other Kiwix books), returns articles as Markdown and exposes the library over MCP. That would make it an offline fallback beside context7 that covers many libraries at once, and its bundled Stack Exchange content goes beyond what context7 offers. Uncle J stays the runtime because Zim Pro only needs an MCP entry, and books are downloaded once and kept on disk. It can run fully offline with a local model, though its MCP search and read work without any model.

Risk: DevDocs ZIM snapshots can trail the newest library versions, and this is a large web app, so how compact its MCP search results are is still unproven.

Scores: tokens 3/5, accuracy 4/5, creativity 3/5, offline 5/5
