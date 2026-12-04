# thuggeelya/mcp-shield

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/thuggeelya/mcp-shield
- Stars: 2 (gh, 2026-12-04)
- Licence: Apache-2.0
- Last commit: 2026-03-27
- Source: discovered · Guardrails and prompt-injection defense (thin)

Security scanner, compliance checker, and runtime proxy for MCP servers. Scans tools for poisoning, injection vectors, dangerous operations. Scores 0-100 with actionable recommendations.

## Take

Uncle J runs many MCP servers but has nothing that scans their tool descriptions for poisoning or injection vectors, or that enforces a per-tool allow/deny list between Claude Code and a server.

It's a Python CLI with three parts: a scanner that grades an MCP server 0-100, a stdio proxy firewall with allow/deny globs and rate limits, and an audit log kept in a local database. It fits as a wrapper script around the servers already registered in claude-code-mcp.json, and Uncle J stays the runtime. It looks more concrete and testable than mcp-fortress, whose README makes big claims with little proof. Its scan output is JSON, so a healthcheck could run it on every server after each stack upgrade.

Risk: The optional  detector uses DeBERTa, a Microsoft model, so it must stay off. That leaves only heuristic checks, which may miss subtle poisoning or flag the stack's own long tool descriptions as false positives.

Scores: tokens 3/5, accuracy 3/5, creativity 2/5, offline 5/5
