# zanetworker/mcp-docling

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/zanetworker/mcp-docling
- Stars: 19 (gh, 2026-12-07)
- Licence: MIT
- Last commit: 2025-04-05
- Source: discovered · Document ingestion and OCR (thin)

An MCP server to help you "play with your documents" via Docling 🐥

## Take

Uncle J has no non-Microsoft way to turn PDFs, scans and office files into text. Its only converter is the markitdown skill, which William's rules exclude.

It's a thin stdio MCP server around IBM's Docling. It converts documents to Markdown with optional OCR, extracts tables as structured data and can batch-convert files. That makes it a drop-in replacement for markitdown: the Markdown it writes can go into jdocmunch, which then serves sections by heading, so Uncle J stays the runtime and nothing else needs replacing. haiku.rag and docling-Studio do more, but each brings its own retrieval, LLM or web stack that overlaps jdocmunch and memweave, and docling-Studio's MCP endpoint has no authentication.

Risk: It looks like a small, lightly maintained wrapper. Docling downloads its layout and OCR models at first run, so they must be fetched once and pinned locally, and the qna_from_document tool depends on IBM Watson X and should be disabled.

Scores: tokens 3/5, accuracy 4/5, creativity 2/5, offline 4/5
