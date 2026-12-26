# gitmotion/ntfy-me-mcp

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/gitmotion/ntfy-me-mcp
- Stars: 79 (gh, 2026-12-26)
- Licence: GPL-3.0
- Last commit: 2026-12-23
- Source: discovered · Messaging gateways and notifications (covered)

An ntfy MCP server for sending/fetching ntfy notifications to self-hosted or ANY ntfy.sh server from AI Agents 📤 (supports secure token auth & more - use with npx or docker!)

## Take

Uncle J's only push and reply channel today is the Telegram gateway, which depends on Telegram's servers; this gives agents an MCP send-and-fetch channel that can run against a self-hosted ntfy server.

It is a small MCP server that sends and fetches ntfy notifications, with token auth, and it can point at any ntfy server, including one run on William's own LAN. It plugs into Uncle J as an MCP server without taking over the runtime. It also gives Uncle J a notification path that keeps working when a vendor goes away, and fetch lets an agent read replies, not only send them. cyanheads/ntfy-mcp-server is a close second.

Risk: The default setup runs  against the public ntfy.sh, which fetches code at run time and uses a hosted server. It must be installed and pinned locally, pointed at a self-hosted ntfy server, and audited before it gets the token.

Scores: tokens 4/5, accuracy 4/5, creativity 3/5, offline 4/5
