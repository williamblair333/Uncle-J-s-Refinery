## 2026-12-23 — The chat page searches the web through the house search page

"Search the web" on the local chat page now asks `https://search.home.arpa` (the home server's SearXNG with Exa behind it) by default, instead of the workstation's own SearXNG, whose engines often refuse. `SEARXNG_URL` still overrides it. The host must trust the house root certificate.

Left: retire the workstation's `searxng` container.
