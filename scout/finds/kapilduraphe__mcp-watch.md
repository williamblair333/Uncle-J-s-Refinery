# kapilduraphe/mcp-watch

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/kapilduraphe/mcp-watch
- Stars: 140 (gh, 2026-12-05)
- Licence: MIT
- Last commit: 2026-11-10
- Source: discovered · Secrets and supply-chain scanning (thin)

A comprehensive security scanner for Model Context Protocol (MCP) servers that detects vulnerabilities and security issues in your MCP server implementations.

## Take

Uncle J has no way to scan an MCP server's code for hardcoded secrets, tool poisoning or prompt injection before adding it to the stack.

mcp-watch is a static scanner, run from the command line or Docker, that checks an MCP project for leaked credentials, hidden instructions in tool descriptions, data-stealing parameters, injection flaws and rug-pull patterns.  gives JSON output, so a script could run it before anything new is cloned or registered, as a security companion to the alternatives-scan download gate. It reads source instead of starting the servers, so it avoids the run-the-commands-in-your-config risk of agent-scan and mcp-shield. agent-scan also likely sends its analysis through Snyk's backend.

Risk: Its checks look like pattern matching, so expect false positives and missed attacks; treat a clean result as a hint, not proof, and pin the npm package because it is a supply-chain risk itself.

Scores: tokens 3/5, accuracy 3/5, creativity 2/5, offline 4/5
