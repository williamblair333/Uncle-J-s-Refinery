# SecretiveShell/MCP-searxng

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/SecretiveShell/MCP-searxng
- Stars: 132 (gh, 2026-12-02)
- Licence: MIT
- Last commit: 2026-05-29
- Source: discovered · Offline web search and research (thin)

MCP server for connecting agentic systems to search systems via searXNG

## Take

Uncle J has no search tool of its own: web lookups go through Claude's hosted WebSearch, and nothing in the stack queries a search engine William runs himself.

It's a small Python MCP server that sends queries to a SearXNG instance, by default one on localhost. It installs with uvx like serena, so it fits the existing pattern, and it pairs well with web2md.py for fetching the pages it finds. Of the five it's the cleanest fit: no browser automation, no API keys, and no public instances it depends on.

Risk: It only lists results and doesn't fetch page content, and the project looks thinly maintained, so William may end up maintaining a fork. Searching still needs internet access, even though the SearXNG instance itself is self-hosted.

Scores: tokens 3/5, accuracy 3/5, creativity 2/5, offline 3/5
