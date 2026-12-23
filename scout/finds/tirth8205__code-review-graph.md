# tirth8205/code-review-graph

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/tirth8205/code-review-graph
- Stars: 33266 (gh, 2026-12-23)
- Licence: MIT
- Last commit: 2026-12-22
- Source: discovered · Code review and verification (covered)

Local-first code intelligence graph for MCP and CLI. Builds a persistent map of your codebase so AI coding tools read only what matters, with benchmarked context reductions on reviews and large-repo workflows.

## Take

A persistent, incrementally updated dependency graph built for reviewing changes, so a review of a diff reads only the files and callers that diff touches.

It is a Python MCP server and CLI that uses Tree-sitter to build a local graph of the codebase, keeps it current as files change, and returns small, exact context for reviewing a change. It plugs in as an MCP server without taking over the runtime, and it could make smart-review and judge runs cheaper. It overlaps heavily with jcodemunch, which already does Tree-sitter indexing and blast-radius analysis, so it is only worth adopting if a head-to-head test on a real PR shows it saves more tokens or catches callers jcodemunch misses. The other candidates are worse: ai-orchestrator has been wiped to an empty placeholder, meer is a full agent runtime, code-assist is built on .NET (Microsoft), and CodeFox mostly duplicates the review-routing skills Uncle J already has.

Risk: It may add little beyond jcodemunch and serena, leaving a second index to keep fresh, and its optional features (any embeddings, the GitHub Action) need checking for downloads at run time or Microsoft dependencies.

Scores: tokens 4/5, accuracy 3/5, creativity 2/5, offline 4/5
