# riseandignite/mcp-shield

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/riseandignite/mcp-shield
- Stars: 555 (gh, 2026-12-16)
- Licence: MIT
- Last commit: 2025-04-26
- Source: discovered · Secrets and supply-chain scanning (thin)

Security scanner for MCP servers

## Take

Uncle J has no automated check that its own MCP servers' tool descriptions are free of poisoning, hidden instructions or exfiltration channels; red-team and blue-team are manual skills.

MCP-Shield is a small CLI that reads MCP config files, connects to each server and flags tool descriptions with hidden instructions, references to sensitive files, possible exfiltration parameters and cross-server shadowing. Its core checks run locally without an AI model. It could be a periodic script, a doctor check or a gate before a new MCP server is registered, and Uncle J stays the runtime. Snyk agent-scan covers more ground, including skills, but its risk analysis depends on Snyk's backend, so it fails the offline rule.

Risk: It has to start every configured stdio server to read its tools, and its local checks are shallow pattern matches. Run it in a sandbox, keep the optional Claude-key analysis off so nothing leaves the machine, and treat a clean result as weak evidence, not proof.

Scores: tokens 4/5, accuracy 2/5, creativity 2/5, offline 4/5
