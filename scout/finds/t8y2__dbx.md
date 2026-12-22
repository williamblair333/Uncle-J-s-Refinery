# t8y2/dbx

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/t8y2/dbx
- Stars: 34287 (gh, 2026-12-22)
- Licence: Apache-2.0
- Last commit: 2026-12-22
- Source: discovered · Tabular data and SQL (covered)

lightweight cross-platform database client for 100+ databases, including MySQL, PostgreSQL, SQLite, Redis, MongoDB, DuckDB, SQL Server, and Dameng. Built-in AI, MCP Server, CLI, desktop and Docker. | 轻量级跨平台数据库管理工具，支持 MySQL、PostgreSQL、SQLite、Redis、MongoDB、达梦等 100+ 数据库，提供桌面端、Docker、CLI、内置 AI 助手和 MCP。

## Take

Uncle J's duckdb and jdatamunch servers cover files and SQL over files, but no MCP server reaches live server databases such as MySQL, Redis or MongoDB in one place.

dbx is a small Rust/Tauri database client for many engines, and it ships its own CLI and MCP server, so Uncle J could call it as a tool while staying the runtime. The others are weaker: duckle is a full ETL platform, apple-health-mcp serves one narrow kind of data, gateway's main feature uses an LLM to generate its API, and PerformanceMonitor is built around SQL Server and a Windows-only Microsoft UI framework (WPF).

Risk: The MCP server may need the desktop app running, and the built-in AI helper may call hosted model APIs, so check that the MCP path runs headless and offline, and that its SQL Server driver doesn't pull in Microsoft code.

Scores: tokens 3/5, accuracy 3/5, creativity 2/5, offline 4/5
