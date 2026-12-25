# PhialsBasement/scheduler-mcp

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/PhialsBasement/scheduler-mcp
- Stars: 59 (gh, 2026-12-25)
- Licence: MIT
- Last commit: 2025-07-24
- Source: discovered · Scheduling and maintenance automation (covered)

MCP Scheduler is a task automation server that lets you schedule shell commands, API calls, AI tasks, and desktop notifications using cron expressions. Built with Model Context Protocol for seamless integration with Claude Desktop and other AI assistants.

## Take

Gives the agent a durable scheduler it can drive over MCP, with run history, so it can create, list and inspect recurring jobs without hand-editing crontab or relying on session-scoped cron tools.

A small Python MCP server that stores cron-style tasks (shell commands, HTTP calls, reminders) in local SQLite and records each run's result. It plugs in over stdio like the other MCP servers, so Uncle J stays the runtime, and it complements the existing cron scripts (check-crontab.sh, cron_catchup.py, ralph-cron-run.sh) rather than replacing them. Its 'AI task' type calls OpenAI and should be left off; shell and HTTP tasks run fully offline.

Risk: It largely overlaps with system cron and the existing cron scripts, and it lets the agent schedule arbitrary shell commands that later run unattended, which is a new attack surface that needs guard-hook coverage. It also looks like a small project that may not be maintained much.

Scores: tokens 3/5, accuracy 3/5, creativity 2/5, offline 4/5
