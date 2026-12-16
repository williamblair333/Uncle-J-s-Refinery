# OvertliDS/mcp-searxng-enhanced

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/OvertliDS/mcp-searxng-enhanced
- Stars: 55 (gh, 2026-12-13)
- Licence: MIT
- Last commit: 2026-05-05
- Source: discovered · Offline web search and research (thin)

Enhanced MCP server for SearXNG: category-aware web-search, web-scraping, and date/time retrieval.

## Take

Uncle J has no web-search MCP of its own: it relies on Claude's hosted WebSearch and WebFetch, and web2md.py only handles fetched pages, so ask_local and other local agents can't search the web.

It's a Python MCP server that sends searches to a SearXNG instance William runs himself, scrapes result pages with citation data, caps words per page and turns PDFs into Markdown with PyMuPDF4LLM. Search stays under his control: there are no API keys and no vendor accounts. The page caps and scrape counts limit how many tokens a result costs. Of the five candidates it's the cleanest fit. The others either use agent-browser and Chromium (one-search), add hosted providers like Serper and Tavily (Kindly), only send queries on to SearXNG (searxng-mul) or depend on public instances run by strangers (searxng-public).

Risk: Searching still needs the internet and a SearXNG container someone has to maintain, the 'offline' part only covers the search engine, not the content, and the scraper may overlap with web2md.py, so check its quality against web2md.py on the same pages before adopting it.

Scores: tokens 3/5, accuracy 3/5, creativity 2/5, offline 2/5
