# w1boost1889M/mcp-fortress

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/w1boost1889M/mcp-fortress
- Stars: 6 (gh, 2026-12-15)
- Licence: MIT
- Last commit: 2026-06-29
- Source: discovered · Guardrails and prompt-injection defense (thin)

🏰 Security firewall & proxy for AI Agent MCP — blocks tool poisoning, prompt injection, data exfiltration and credential theft before they reach your upstream server. Zero dependencies. Built by Avoceous.

## Take

Uncle J has no layer that checks MCP tool descriptions and results for poisoning, rug-pull schema changes, hidden Unicode or leaked secrets before they reach Claude.

It's a stdlib-only Python proxy that sits between the client and existing MCP servers. It pins tool manifests with HMAC, flags zero-width characters, schema drift and typosquatted tool names, and scans inputs and outputs for secrets under YAML allow/block/approve rules. It can wrap the eight registered servers without replacing anything, runs fully offline, and adds the MCP-boundary checks that the existing action_guard and approval_gate scripts don't cover.

Risk: The README makes big claims and the author is unknown, so the detection may be shallow regex work. As an inline proxy it adds latency and a new failure point for every MCP call, so audit the code and run it on one server before wrapping all of them.

Scores: tokens 3/5, accuracy 3/5, creativity 3/5, offline 5/5
